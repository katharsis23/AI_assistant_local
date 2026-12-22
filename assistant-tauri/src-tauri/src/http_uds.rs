//! Minimal HTTP/1.1 client over a Unix domain socket (ADR-023).
//!
//! Browser `fetch` cannot open a UDS, so the transport lives here and Tauri
//! commands call it. `request` buffers a whole response, sends
//! `Connection: close` and reads to EOF: no keep-alive, and the only framing
//! it must understand is Content-Length or chunked. `stream` speaks the same
//! HTTP/1.1 for `POST /chat/stream` (B6): it decodes the chunked body as it
//! arrives and hands every Server-Sent Events frame to the caller at once, so
//! deltas reach the window before the turn ends.

use std::path::{Path, PathBuf};
use std::time::{Duration, Instant};

use serde::{Deserialize, Serialize};
use serde_json::Value;
use tauri::ipc::Channel;
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::UnixStream;
use tokio::time::timeout;

/// Upper bound for one request. Chat generation can take minutes (the Ollama
/// provider's own request timeout is 300 s), so the transport must not cut a
/// healthy turn short; a stalled server is reported instead of hanging forever.
const REQUEST_TIMEOUT: Duration = Duration::from_secs(300);

/// Read size while streaming: small enough that a delta is forwarded as soon as
/// the server flushes it.
const STREAM_CHUNK: usize = 4096;

/// Guard while streaming: a response head that never ends must not grow the
/// buffer without bound.
const MAX_HEAD: usize = 16 * 1024;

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
    let mut stream = connect(&socket).await?;
    write_request(&mut stream, method, path, body, "application/json").await?;

    let mut raw = Vec::new();
    stream.read_to_end(&mut raw).await.map_err(transport_error)?;

    let (status, body) = parse_response(&raw)?;
    let text = String::from_utf8_lossy(&body);
    if status >= 400 {
        return Err(error_from_body(status, &body));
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

/// Stream one `POST` as Server-Sent Events, forwarding every frame (B6).
///
/// `on_event` receives each `ChatStreamEvent` JSON object as soon as its frame
/// arrives, so the WebView can render deltas before the turn ends. Failures
/// before the stream opened (connection refused, non-2xx status) and an `error`
/// frame inside the stream are both returned as `ApiError`, so the caller has
/// one error path; the `error` frame itself is not forwarded. A stream that
/// ends without a `done` frame is a `transport_error`, because the turn was cut
/// off and the caller would otherwise wait for a result that never comes.
pub async fn stream(path: &str, body: &Value, on_event: &Channel<Value>) -> Result<(), ApiError> {
    let started = Instant::now();
    let socket = socket_path();
    let mut on_frame = |frame: Value| {
        on_event.send(frame).map_err(|err| {
            ApiError::new(
                "transport_error",
                format!("The window stopped accepting stream events: {err}"),
            )
        })
    };
    let result = timeout(
        REQUEST_TIMEOUT,
        stream_to(&socket, path, body, &mut on_frame),
    )
    .await;
    let elapsed = started.elapsed().as_secs_f64() * 1000.0;
    match result {
        Ok(Ok((status, frames))) => {
            eprintln!("[transport] POST {path} -> {status} ({elapsed:.1} ms, {frames} events)");
            Ok(())
        }
        Ok(Err(error)) => {
            eprintln!(
                "[transport] POST {path} !! {}: {} ({elapsed:.1} ms)",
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
                "[transport] POST {path} !! {}: {} ({elapsed:.1} ms)",
                error.code, error.message
            );
            Err(error)
        }
    }
}

/// The streaming exchange against one socket, split out so tests can drive it
/// without environment variables or a Tauri window. `on_frame` stays generic
/// (not `dyn`) so the future keeps `Send`, which the Tauri command macro needs.
async fn stream_to<F>(
    socket: &Path,
    path: &str,
    body: &Value,
    on_frame: &mut F,
) -> Result<(u16, usize), ApiError>
where
    F: FnMut(Value) -> Result<(), ApiError> + Send,
{
    let mut stream = connect(socket).await?;
    write_request(&mut stream, "POST", path, Some(body), "text/event-stream").await?;

    let (head, mut pending) = read_head(&mut stream).await?;
    let (status, chunked) = parse_head(&head)?;
    if status >= 400 {
        stream
            .read_to_end(&mut pending)
            .await
            .map_err(transport_error)?;
        let body = if chunked {
            decode_chunked(&pending)
        } else {
            pending
        };
        return Err(error_from_body(status, &body));
    }

    let mut decoder = ChunkedBody::new();
    let mut framer = SseFramer::new();
    let mut frames = 0usize;
    let mut finished = false;
    let mut eof = false;
    loop {
        let payload = if chunked {
            decoder.push(&pending)?
        } else {
            std::mem::take(&mut pending)
        };
        pending.clear();
        for frame in framer.push(&payload)? {
            if let Some(error) = error_frame(&frame) {
                return Err(error);
            }
            if frame.get("type").and_then(Value::as_str) == Some("done") {
                finished = true;
            }
            frames += 1;
            on_frame(frame)?;
        }
        if eof {
            break;
        }
        let mut chunk = [0u8; STREAM_CHUNK];
        let read = stream.read(&mut chunk).await.map_err(transport_error)?;
        if read == 0 {
            eof = true;
        } else {
            pending.extend_from_slice(&chunk[..read]);
        }
    }
    if !finished {
        return Err(ApiError::new(
            "transport_error",
            "The API closed the stream before the turn finished.",
        ));
    }
    Ok((status, frames))
}

async fn connect(socket: &Path) -> Result<UnixStream, ApiError> {
    UnixStream::connect(socket).await.map_err(|err| {
        ApiError::new(
            "transport_error",
            format!(
                "Cannot connect to the assistant API at {}: {err} (EC-10).",
                socket.display()
            ),
        )
    })
}

async fn write_request(
    stream: &mut UnixStream,
    method: &str,
    path: &str,
    body: Option<&Value>,
    accept: &str,
) -> Result<(), ApiError> {
    let payload = match body {
        Some(value) => serde_json::to_vec(value)
            .map_err(|err| ApiError::new("invalid_request", err.to_string()))?,
        None => Vec::new(),
    };
    let mut head = format!(
        "{method} {path} HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\nAccept: {accept}\r\n"
    );
    if !payload.is_empty() {
        head.push_str("Content-Type: application/json\r\n");
    }
    head.push_str(&format!("Content-Length: {}\r\n\r\n", payload.len()));

    stream.write_all(head.as_bytes()).await.map_err(transport_error)?;
    stream.write_all(&payload).await.map_err(transport_error)?;
    stream.flush().await.map_err(transport_error)?;
    Ok(())
}

/// Read up to the end of the response head; returns it with any body bytes
/// that arrived in the same read.
async fn read_head(stream: &mut UnixStream) -> Result<(String, Vec<u8>), ApiError> {
    let mut raw = Vec::new();
    loop {
        if let Some(split) = find(&raw, b"\r\n\r\n") {
            let head = String::from_utf8_lossy(&raw[..split]).into_owned();
            return Ok((head, raw[split + 4..].to_vec()));
        }
        if raw.len() > MAX_HEAD {
            return Err(ApiError::new(
                "transport_error",
                "The API response head is too large.",
            ));
        }
        let mut chunk = [0u8; STREAM_CHUNK];
        let read = stream.read(&mut chunk).await.map_err(transport_error)?;
        if read == 0 {
            return Err(ApiError::new(
                "transport_error",
                "The API closed the connection before answering.",
            ));
        }
        raw.extend_from_slice(&chunk[..read]);
    }
}

/// Rebuild the shared `{code, message}` envelope a failed response carried.
fn error_from_body(status: u16, body: &[u8]) -> ApiError {
    let text = String::from_utf8_lossy(body);
    let error: ErrorPayload =
        serde_json::from_str(&text).unwrap_or(ErrorPayload { code: None, message: None });
    ApiError::new(
        error.code.unwrap_or_else(|| "assistant_error".to_string()),
        error
            .message
            .unwrap_or_else(|| format!("The API returned HTTP {status}.")),
    )
}

/// An `error` event inside an open stream, as the typed error it carries.
fn error_frame(frame: &Value) -> Option<ApiError> {
    if frame.get("type").and_then(Value::as_str) != Some("error") {
        return None;
    }
    let error = frame.get("error");
    let code = error
        .and_then(|envelope| envelope.get("code"))
        .and_then(Value::as_str)
        .unwrap_or("assistant_error");
    let message = error
        .and_then(|envelope| envelope.get("message"))
        .and_then(Value::as_str)
        .unwrap_or("The assistant turn failed while streaming.");
    Some(ApiError::new(code, message))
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
    let (status, chunked) = parse_head(&head)?;
    let body = if chunked {
        decode_chunked(body)
    } else {
        body.to_vec()
    };
    Ok((status, body))
}

/// The status code and the chunked flag of a response head.
fn parse_head(head: &str) -> Result<(u16, bool), ApiError> {
    let status = head
        .lines()
        .next()
        .and_then(|line| line.split_whitespace().nth(1))
        .and_then(|code| code.parse::<u16>().ok())
        .ok_or_else(|| {
            ApiError::new("transport_error", "The API returned a malformed status line.")
        })?;
    let chunked = head.to_ascii_lowercase().contains("transfer-encoding: chunked");
    Ok((status, chunked))
}

/// Decode a `Transfer-Encoding: chunked` body that arrives in pieces (B6).
///
/// The buffered [`decode_chunked`] needs the whole body; a streamed response
/// does not have it yet, so the framing states (size line, payload, the CRLF
/// after it) are tracked across reads and every payload byte is returned as
/// soon as it is available.
struct ChunkedBody {
    buffer: Vec<u8>,
    remaining: usize,
    state: ChunkState,
}

enum ChunkState {
    SizeLine,
    Payload,
    Terminator,
    Done,
}

impl ChunkedBody {
    fn new() -> Self {
        Self {
            buffer: Vec::new(),
            remaining: 0,
            state: ChunkState::SizeLine,
        }
    }

    fn push(&mut self, bytes: &[u8]) -> Result<Vec<u8>, ApiError> {
        self.buffer.extend_from_slice(bytes);
        let mut out = Vec::new();
        loop {
            match self.state {
                ChunkState::Done => break,
                ChunkState::SizeLine => {
                    let Some(end) = find(&self.buffer, b"\r\n") else {
                        break;
                    };
                    let line = String::from_utf8_lossy(&self.buffer[..end]).into_owned();
                    self.buffer.drain(..end + 2);
                    let size = line.split(';').next().unwrap_or("").trim();
                    let size = usize::from_str_radix(size, 16).map_err(|_| {
                        ApiError::new("transport_error", "The API sent a malformed chunk size.")
                    })?;
                    if size == 0 {
                        self.state = ChunkState::Done;
                    } else {
                        self.remaining = size;
                        self.state = ChunkState::Payload;
                    }
                }
                ChunkState::Payload => {
                    if self.remaining == 0 {
                        self.state = ChunkState::Terminator;
                        continue;
                    }
                    if self.buffer.is_empty() {
                        break;
                    }
                    let take = self.remaining.min(self.buffer.len());
                    out.extend_from_slice(&self.buffer[..take]);
                    self.buffer.drain(..take);
                    self.remaining -= take;
                }
                ChunkState::Terminator => {
                    if self.buffer.len() < 2 {
                        break;
                    }
                    if self.buffer.starts_with(b"\r\n") {
                        self.buffer.drain(..2);
                    }
                    self.state = ChunkState::SizeLine;
                }
            }
        }
        Ok(out)
    }
}

/// Split a Server-Sent Events byte stream into decoded `data:` payloads (B6).
///
/// Frames arrive split at arbitrary byte boundaries, so the framer keeps the
/// unfinished line and the accumulated `data:` lines of the current event;
/// blank lines dispatch an event, `:` comments and other fields are ignored,
/// and several `data:` lines of one event are joined with a newline (SSE).
struct SseFramer {
    line: Vec<u8>,
    data: String,
}

impl SseFramer {
    fn new() -> Self {
        Self {
            line: Vec::new(),
            data: String::new(),
        }
    }

    fn push(&mut self, bytes: &[u8]) -> Result<Vec<Value>, ApiError> {
        self.line.extend_from_slice(bytes);
        let mut out = Vec::new();
        while let Some(end) = self.line.iter().position(|byte| *byte == b'\n') {
            let raw: Vec<u8> = self.line.drain(..=end).collect();
            let mut line = String::from_utf8_lossy(&raw[..end]).into_owned();
            if line.ends_with('\r') {
                line.pop();
            }
            if line.is_empty() {
                let payload = std::mem::take(&mut self.data);
                if payload.trim().is_empty() {
                    continue;
                }
                let event = serde_json::from_str(payload.trim()).map_err(|err| {
                    ApiError::new(
                        "invalid_provider_response",
                        format!("The API streamed an event that is not valid JSON: {err}"),
                    )
                })?;
                out.push(event);
            } else if let Some(rest) = line.strip_prefix("data:") {
                let rest = rest.strip_prefix(' ').unwrap_or(rest);
                if !self.data.is_empty() {
                    self.data.push('\n');
                }
                self.data.push_str(rest);
            }
        }
        Ok(out)
    }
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

    #[test]
    fn decodes_a_chunked_body_split_across_reads() {
        let raw = b"5\r\nhello\r\n6\r\n world\r\n0\r\n\r\n";
        let mut decoder = ChunkedBody::new();
        let mut out = Vec::new();
        for byte in raw {
            out.extend(decoder.push(std::slice::from_ref(byte)).expect("chunk"));
        }
        assert_eq!(out, b"hello world".to_vec());
    }

    #[test]
    fn chunked_decoder_stops_at_the_terminator() {
        let mut decoder = ChunkedBody::new();
        let decoded = decoder.push(b"4\r\nbody\r\n0\r\n\r\n").expect("chunk");
        assert_eq!(decoded, b"body".to_vec());
        // Anything after the zero-size chunk is a trailer, never payload.
        assert!(decoder.push(b"trailing").expect("chunk").is_empty());
    }

    #[test]
    fn rejects_a_malformed_chunk_size() {
        let mut decoder = ChunkedBody::new();
        let error = decoder.push(b"zz\r\nbody\r\n").expect_err("malformed");
        assert_eq!(error.code, "transport_error");
    }

    #[test]
    fn sse_framer_assembles_frames_split_across_reads() {
        let frames = concat!(
            "data: {\"type\":\"delta\",\"text\":\"Hel\"}\n\n",
            "data: {\"type\":\"delta\",\"text\":\"lo\"}\n\n",
        );
        let mut framer = SseFramer::new();
        let mut events = Vec::new();
        for part in frames.as_bytes().chunks(5) {
            events.extend(framer.push(part).expect("frame"));
        }
        assert_eq!(events.len(), 2);
        assert_eq!(events[0]["text"], "Hel");
        assert_eq!(events[1]["text"], "lo");
    }

    #[test]
    fn sse_framer_ignores_comments_and_joins_data_lines() {
        let mut framer = SseFramer::new();
        let events = framer
            .push(b": keep-alive\n\ndata: {\"type\":\"delta\",\ndata: \"text\":\"ok\"}\n\n")
            .expect("frames");
        assert_eq!(events.len(), 1);
        assert_eq!(events[0]["text"], "ok");
    }

    #[test]
    fn sse_framer_reports_invalid_json() {
        let mut framer = SseFramer::new();
        let error = framer.push(b"data: not-json\n\n").expect_err("invalid");
        assert_eq!(error.code, "invalid_provider_response");
    }

    #[test]
    fn error_frames_become_typed_errors() {
        let frame: Value = serde_json::json!({
            "type": "error",
            "text": "",
            "tool_event": null,
            "result": null,
            "error": {"code": "provider_timeout", "message": "timed out"}
        });
        let error = error_frame(&frame).expect("error");
        assert_eq!(error.code, "provider_timeout");
        assert_eq!(error.message, "timed out");
        assert!(error_frame(&serde_json::json!({"type": "delta", "text": "x"})).is_none());
        assert!(error_frame(&serde_json::json!({"type": "done", "result": {}})).is_none());
    }

    /// Answer one request with `chunks`, flushing between them the way a
    /// streamed response does, then close.
    fn spawn_fake_api(path: &Path, chunks: Vec<Vec<u8>>) -> std::thread::JoinHandle<()> {
        let listener = std::os::unix::net::UnixListener::bind(path).expect("bind");
        std::thread::spawn(move || {
            let (mut socket, _) = listener.accept().expect("accept");
            let mut request = [0u8; 2048];
            let _ = std::io::Read::read(&mut socket, &mut request);
            for part in chunks {
                if std::io::Write::write_all(&mut socket, &part).is_err() {
                    return;
                }
                let _ = std::io::Write::flush(&mut socket);
                std::thread::sleep(Duration::from_millis(2));
            }
        })
    }

    fn temporary_socket(name: &str) -> PathBuf {
        let path = std::env::temp_dir().join(format!(
            "assistant-{name}-{}-{:?}.sock",
            std::process::id(),
            std::thread::current().id()
        ));
        let _ = std::fs::remove_file(&path);
        path
    }

    /// Frame `payload` as a chunked body in pieces of `size` bytes.
    fn chunked(payload: &str, size: usize) -> Vec<u8> {
        let mut out = Vec::new();
        for part in payload.as_bytes().chunks(size) {
            out.extend_from_slice(format!("{:x}\r\n", part.len()).as_bytes());
            out.extend_from_slice(part);
            out.extend_from_slice(b"\r\n");
        }
        out.extend_from_slice(b"0\r\n\r\n");
        out
    }

    /// Split the response into small writes so frames and chunks arrive apart.
    fn stream_response(head: &str, body: Vec<u8>, size: usize) -> Vec<Vec<u8>> {
        let mut response = head.as_bytes().to_vec();
        response.extend(body);
        response.chunks(size).map(<[u8]>::to_vec).collect()
    }

    fn collect_frames(path: &Path) -> Result<(Vec<Value>, (u16, usize)), ApiError> {
        let mut seen: Vec<Value> = Vec::new();
        let result = tauri::async_runtime::block_on(stream_to(
            path,
            "/chat/stream",
            &serde_json::json!({"persona_id": "p1", "text": "hi"}),
            &mut |frame| {
                seen.push(frame);
                Ok(())
            },
        ));
        result.map(|stats| (seen, stats))
    }

    #[test]
    fn stream_forwards_every_frame_and_finishes_on_done() {
        let path = temporary_socket("stream-ok");
        let frames = concat!(
            "data: {\"type\":\"delta\",\"text\":\"Hel\"}\n\n",
            "data: {\"type\":\"tool\",\"tool_event\":{\"tool_name\":\"remember\",\"ok\":true,\"summary\":\"saved\"}}\n\n",
            "data: {\"type\":\"done\",\"result\":{\"chat_id\":\"c1\"}}\n\n",
        );
        let head =
            "HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nTransfer-Encoding: chunked\r\n\r\n";
        let server = spawn_fake_api(&path, stream_response(head, chunked(frames, 9), 29));
        let (seen, (status, count)) = collect_frames(&path).expect("stream");
        assert_eq!(status, 200);
        assert_eq!(count, 3);
        assert_eq!(seen[0]["text"], "Hel");
        assert_eq!(seen[1]["tool_event"]["tool_name"], "remember");
        assert_eq!(seen[2]["result"]["chat_id"], "c1");
        server.join().expect("server");
        let _ = std::fs::remove_file(&path);
    }

    #[test]
    fn stream_reads_a_body_without_chunked_framing() {
        let path = temporary_socket("stream-plain");
        let frames = concat!(
            "data: {\"type\":\"delta\",\"text\":\"ok\"}\n\n",
            "data: {\"type\":\"done\",\"result\":{\"chat_id\":\"c2\"}}\n\n",
        );
        let head = "HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n\r\n";
        let server = spawn_fake_api(&path, stream_response(head, frames.as_bytes().to_vec(), 13));
        let (seen, (status, count)) = collect_frames(&path).expect("stream");
        assert_eq!(status, 200);
        assert_eq!(count, 2);
        assert_eq!(seen[1]["result"]["chat_id"], "c2");
        server.join().expect("server");
        let _ = std::fs::remove_file(&path);
    }

    #[test]
    fn stream_returns_the_error_envelope_before_it_starts() {
        let path = temporary_socket("stream-preflight");
        let body = r#"{"code":"unsupported_capability","message":"This provider cannot stream."}"#;
        let head = "HTTP/1.1 501 Not Implemented\r\nContent-Type: application/json\r\nTransfer-Encoding: chunked\r\n\r\n";
        let server = spawn_fake_api(&path, stream_response(head, chunked(body, 20), 64));
        let mut seen = 0usize;
        let result = tauri::async_runtime::block_on(stream_to(
            &path,
            "/chat/stream",
            &serde_json::json!({"persona_id": "p1", "text": "hi"}),
            &mut |_| {
                seen += 1;
                Ok(())
            },
        ));
        let error = result.expect_err("pre-flight failure");
        assert_eq!(error.code, "unsupported_capability");
        assert_eq!(error.message, "This provider cannot stream.");
        assert_eq!(seen, 0);
        server.join().expect("server");
        let _ = std::fs::remove_file(&path);
    }

    #[test]
    fn stream_maps_an_error_frame_to_a_typed_error() {
        let path = temporary_socket("stream-error");
        let frames = concat!(
            "data: {\"type\":\"delta\",\"text\":\"partial\"}\n\n",
            "data: {\"type\":\"error\",\"error\":{\"code\":\"provider_timeout\",\"message\":\"timed out\"}}\n\n",
        );
        let head =
            "HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nTransfer-Encoding: chunked\r\n\r\n";
        let server = spawn_fake_api(&path, stream_response(head, chunked(frames, 11), 31));
        let mut seen: Vec<Value> = Vec::new();
        let result = tauri::async_runtime::block_on(stream_to(
            &path,
            "/chat/stream",
            &serde_json::json!({"persona_id": "p1", "text": "hi"}),
            &mut |frame| {
                seen.push(frame);
                Ok(())
            },
        ));
        let error = result.expect_err("mid-stream failure");
        assert_eq!(error.code, "provider_timeout");
        assert_eq!(error.message, "timed out");
        // The failure is reported as an error; it is not forwarded as an event.
        assert_eq!(seen.len(), 1);
        assert_eq!(seen[0]["text"], "partial");
        server.join().expect("server");
        let _ = std::fs::remove_file(&path);
    }

    #[test]
    fn stream_reports_a_cut_off_turn() {
        let path = temporary_socket("stream-cut");
        let frames = "data: {\"type\":\"delta\",\"text\":\"half\"}\n\n";
        let head =
            "HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nTransfer-Encoding: chunked\r\n\r\n";
        let server = spawn_fake_api(&path, stream_response(head, chunked(frames, 7), 17));
        let result = tauri::async_runtime::block_on(stream_to(
            &path,
            "/chat/stream",
            &serde_json::json!({"persona_id": "p1", "text": "hi"}),
            &mut |_| Ok(()),
        ));
        let error = result.expect_err("cut off");
        assert_eq!(error.code, "transport_error");
        assert_eq!(
            error.message,
            "The API closed the stream before the turn finished."
        );
        server.join().expect("server");
        let _ = std::fs::remove_file(&path);
    }
}
