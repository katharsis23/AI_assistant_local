//! Minimal HTTP/1.1 client over a Unix domain socket (ADR-023).
//!
//! Browser `fetch` cannot open a UDS, so the transport lives here and Tauri
//! commands call it. Every request is fully buffered, sends `Connection: close`
//! and reads to EOF: no keep-alive, no streaming, and the only framing we must
//! understand is Content-Length or chunked.

use std::path::PathBuf;
use std::time::{Duration, Instant};

use serde::{Deserialize, Serialize};
use serde_json::Value;
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::UnixStream;
use tokio::time::timeout;

/// Upper bound for one request. Chat generation can take minutes (the Ollama
/// provider's own request timeout is 300 s), so the transport must not cut a
/// healthy turn short; a stalled server is reported instead of hanging forever.
const REQUEST_TIMEOUT: Duration = Duration::from_secs(300);

/// The `{code, message}` envelope the backend returns; Tauri serialises it as
/// the rejection value so the TypeScript client can rebuild `BackendError`.
#[derive(Debug, Serialize)]
pub struct ApiError {
    pub code: String,
    pub message: String,
}

impl ApiError {
    pub fn new(code: impl Into<String>, message: impl Into<String>) -> Self {
        Self { code: code.into(), message: message.into() }
    }
}

#[derive(Debug, Deserialize)]
struct ErrorPayload {
    code: Option<String>,
    message: Option<String>,
}

/// Resolve the socket the way the server does.
///
/// `ASSISTANT_TRANSPORT__SOCKET_PATH` is the backend's own setting
/// (`transport.socket_path`); `ASSISTANT_SOCKET_PATH` is a short alias for the
/// app. Both win over the XDG default, which mirrors `default_socket_path()`.
pub fn socket_path() -> PathBuf {
    let configured = std::env::var("ASSISTANT_TRANSPORT__SOCKET_PATH").ok();
    let alias = std::env::var("ASSISTANT_SOCKET_PATH").ok();
    let runtime_dir = std::env::var("XDG_RUNTIME_DIR").ok();
    resolve_socket_path(
        configured.as_deref(),
        alias.as_deref(),
        runtime_dir.as_deref(),
    )
}

/// Pure resolver so the precedence is unit-testable without touching the env.
fn resolve_socket_path(
    configured: Option<&str>,
    alias: Option<&str>,
    runtime_dir: Option<&str>,
) -> PathBuf {
    for candidate in [configured, alias] {
        if let Some(path) = candidate {
            if !path.is_empty() {
                return PathBuf::from(path);
            }
        }
    }
    if let Some(dir) = runtime_dir {
        if !dir.is_empty() {
            return PathBuf::from(dir).join("assistant").join("api.sock");
        }
    }
    let uid = unsafe { libc::getuid() };
    PathBuf::from(format!("/tmp/assistant-{uid}")).join("api.sock")
}

/// Send one JSON request, log the exchange and return the decoded body.
///
/// Every call prints one line to stderr (visible in the `tauri dev` terminal):
/// the method, path, HTTP status and duration, or the error envelope. Prompts
/// and response bodies are not logged.
pub async fn request(method: &str, path: &str, body: Option<&Value>) -> Result<Value, ApiError> {
    let started = Instant::now();
    let result = timeout(REQUEST_TIMEOUT, request_inner(method, path, body)).await;
    let elapsed = started.elapsed().as_secs_f64() * 1000.0;
    match result {
        Ok(Ok((status, value))) => {
            eprintln!("[transport] {method} {path} -> {status} ({elapsed:.1} ms)");
            Ok(value)
        }
        Ok(Err(error)) => {
            eprintln!(
                "[transport] {method} {path} !! {}: {} ({elapsed:.1} ms)",
                error.code, error.message
            );
            Err(error)
        }
        Err(_) => {
            let error = ApiError::new(
                "transport_error",
                format!(
                    "The assistant API did not respond within {} s.",
                    REQUEST_TIMEOUT.as_secs()
                ),
            );
            eprintln!(
                "[transport] {method} {path} !! {}: {} ({elapsed:.1} ms)",
                error.code, error.message
            );
            Err(error)
        }
    }
}

async fn request_inner(
    method: &str,
    path: &str,
    body: Option<&Value>,
) -> Result<(u16, Value), ApiError> {
    let socket = socket_path();
    let mut stream = UnixStream::connect(&socket).await.map_err(|err| {
        ApiError::new(
            "transport_error",
            format!(
                "Cannot connect to the assistant API at {}: {err} (EC-10).",
                socket.display()
            ),
        )
    })?;

    let payload = match body {
        Some(value) => serde_json::to_vec(value)
            .map_err(|err| ApiError::new("invalid_request", err.to_string()))?,
        None => Vec::new(),
    };
    let mut head = format!(
        "{method} {path} HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\nAccept: application/json\r\n"
    );
    if !payload.is_empty() {
        head.push_str("Content-Type: application/json\r\n");
    }
    head.push_str(&format!("Content-Length: {}\r\n\r\n", payload.len()));

    stream.write_all(head.as_bytes()).await.map_err(transport_error)?;
    stream.write_all(&payload).await.map_err(transport_error)?;
    stream.flush().await.map_err(transport_error)?;

    let mut raw = Vec::new();
    stream.read_to_end(&mut raw).await.map_err(transport_error)?;

    let (status, body) = parse_response(&raw)?;
    let text = String::from_utf8_lossy(&body);
    if status >= 400 {
        let error: ErrorPayload = serde_json::from_str(&text)
            .unwrap_or(ErrorPayload { code: None, message: None });
        return Err(ApiError::new(
            error.code.unwrap_or_else(|| "assistant_error".to_string()),
            error
                .message
                .unwrap_or_else(|| format!("The API returned HTTP {status}.")),
        ));
    }
    if status == 204 || text.trim().is_empty() {
        return Ok((status, Value::Null));
    }
    let value = serde_json::from_str(&text).map_err(|err| {
        ApiError::new(
            "invalid_provider_response",
            format!("The API returned invalid JSON: {err}"),
        )
    })?;
    Ok((status, value))
}

fn transport_error(err: std::io::Error) -> ApiError {
    ApiError::new("transport_error", err.to_string())
}

fn find(haystack: &[u8], needle: &[u8]) -> Option<usize> {
    haystack.windows(needle.len()).position(|window| window == needle)
}

fn parse_response(raw: &[u8]) -> Result<(u16, Vec<u8>), ApiError> {
    let split = find(raw, b"\r\n\r\n").ok_or_else(|| {
        ApiError::new("transport_error", "The API response had no header terminator.")
    })?;
    let head = String::from_utf8_lossy(&raw[..split]);
    let body = &raw[split + 4..];
    let status = head
        .lines()
        .next()
        .and_then(|line| line.split_whitespace().nth(1))
        .and_then(|code| code.parse::<u16>().ok())
        .ok_or_else(|| {
            ApiError::new("transport_error", "The API returned a malformed status line.")
        })?;
    let body = if head.to_ascii_lowercase().contains("transfer-encoding: chunked") {
        decode_chunked(body)
    } else {
        body.to_vec()
    };
    Ok((status, body))
}

fn decode_chunked(bytes: &[u8]) -> Vec<u8> {
    let mut out = Vec::new();
    let mut rest = bytes;
    loop {
        let Some(end) = find(rest, b"\r\n") else { break };
        let size = String::from_utf8_lossy(&rest[..end]);
        let size = usize::from_str_radix(
            size.trim().split(';').next().unwrap_or("0").trim(),
            16,
        )
        .unwrap_or(0);
        if size == 0 {
            break;
        }
        let start = end + 2;
        if rest.len() < start + size {
            out.extend_from_slice(&rest[start..]);
            break;
        }
        out.extend_from_slice(&rest[start..start + size]);
        rest = &rest[start + size..];
        if rest.starts_with(b"\r\n") {
            rest = &rest[2..];
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn explicit_socket_path_wins() {
        let path = resolve_socket_path(Some("/tmp/custom.sock"), None, Some("/run/user/1000"));
        assert_eq!(path, PathBuf::from("/tmp/custom.sock"));
    }

    #[test]
    fn server_env_var_wins_over_the_alias() {
        let path = resolve_socket_path(
            Some("/srv/assistant.sock"),
            Some("/tmp/alias.sock"),
            Some("/run/user/1000"),
        );
        assert_eq!(path, PathBuf::from("/srv/assistant.sock"));
    }

    #[test]
    fn alias_is_used_when_the_server_variable_is_empty() {
        let path = resolve_socket_path(Some(""), Some("/tmp/alias.sock"), None);
        assert_eq!(path, PathBuf::from("/tmp/alias.sock"));
    }

    #[test]
    fn runtime_dir_is_used_without_an_explicit_path() {
        let path = resolve_socket_path(None, None, Some("/run/user/1000"));
        assert_eq!(path, PathBuf::from("/run/user/1000/assistant/api.sock"));
    }

    #[test]
    fn empty_values_fall_back_to_the_per_user_temp_path() {
        let path = resolve_socket_path(Some(""), Some(""), Some(""));
        let uid = unsafe { libc::getuid() };
        assert_eq!(
            path,
            PathBuf::from(format!("/tmp/assistant-{uid}/api.sock"))
        );
    }

    #[test]
    fn parses_a_json_response_and_status() {
        let raw = b"HTTP/1.1 200 OK\r\nContent-Length: 15\r\n\r\n{\"status\":\"ok\"}";
        let (status, body) = parse_response(raw).expect("response");
        assert_eq!(status, 200);
        assert_eq!(body, b"{\"status\":\"ok\"}".to_vec());
    }

    #[test]
    fn decodes_a_chunked_body() {
        let raw = b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n5\r\nhello\r\n0\r\n\r\n";
        let (status, body) = parse_response(raw).expect("response");
        assert_eq!(status, 200);
        assert_eq!(body, b"hello".to_vec());
    }
}
