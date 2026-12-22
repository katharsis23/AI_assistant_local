//! Narrow Tauri commands: one per `AssistantClient` operation.
//!
//! Each command is a thin proxy to `http_uds::request`; validation and
//! orchestration stay in the Python facade. Arguments are camelCase on the
//! JavaScript side (Tauri's default rename) so the TypeScript client passes
//! `personaId`, `chatId`, ... unchanged.

use serde_json::{json, Value};
use tauri::command;
use tauri::ipc::Channel;

use crate::http_uds::{request, stream, ApiError};

#[command(rename_all = "camelCase")]
pub async fn health() -> Result<Value, ApiError> {
    request("GET", "/health", None).await
}

#[command(rename_all = "camelCase")]
pub async fn diagnostics() -> Result<Value, ApiError> {
    request("GET", "/diagnostics", None).await
}

#[command(rename_all = "camelCase")]
pub async fn list_chats() -> Result<Value, ApiError> {
    request("GET", "/chats", None).await
}

#[command(rename_all = "camelCase")]
pub async fn create_chat(persona_id: String) -> Result<Value, ApiError> {
    let body = json!({ "persona_id": persona_id });
    request("POST", "/chats", Some(&body)).await
}

#[command(rename_all = "camelCase")]
pub async fn delete_chat(chat_id: String) -> Result<Value, ApiError> {
    let path = format!("/chats/{chat_id}");
    request("DELETE", &path, None).await
}

#[command(rename_all = "camelCase")]
pub async fn get_history(chat_id: String, limit: Option<u32>) -> Result<Value, ApiError> {
    let limit = limit.unwrap_or(50);
    let path = format!("/chats/{chat_id}/messages?limit={limit}");
    request("GET", &path, None).await
}

#[command(rename_all = "camelCase")]
pub async fn chat(
    chat_id: Option<String>,
    persona_id: String,
    text: String,
) -> Result<Value, ApiError> {
    let body = json!({ "chat_id": chat_id, "persona_id": persona_id, "text": text });
    request("POST", "/chat", Some(&body)).await
}

/// Stream one chat turn (B6): every `ChatStreamEvent` frame is pushed to
/// `on_event` as soon as it is read from the socket, and the command resolves
/// when the turn finished. Errors — a pre-flight status or an `error` frame —
/// reject with the shared `{code, message}` envelope, so the frontend keeps one
/// error type.
#[command(rename_all = "camelCase")]
pub async fn chat_stream(
    chat_id: Option<String>,
    persona_id: String,
    text: String,
    on_event: Channel<Value>,
) -> Result<(), ApiError> {
    let body = json!({ "chat_id": chat_id, "persona_id": persona_id, "text": text });
    stream("/chat/stream", &body, &on_event).await
}

#[command(rename_all = "camelCase")]
pub async fn list_personas() -> Result<Value, ApiError> {
    request("GET", "/personas", None).await
}

#[command(rename_all = "camelCase")]
pub async fn get_persona(persona_id: String) -> Result<Value, ApiError> {
    let path = format!("/personas/{persona_id}");
    request("GET", &path, None).await
}

#[command(rename_all = "camelCase")]
pub async fn save_persona(persona: Value) -> Result<Value, ApiError> {
    let id = persona.get("id").and_then(Value::as_str).ok_or_else(|| {
        ApiError::new("invalid_request", "The persona has no id.")
    })?;
    let path = format!("/personas/{id}");
    request("PUT", &path, Some(&persona)).await
}

#[command(rename_all = "camelCase")]
pub async fn delete_persona(persona_id: String) -> Result<Value, ApiError> {
    let path = format!("/personas/{persona_id}");
    request("DELETE", &path, None).await
}

#[command(rename_all = "camelCase")]
pub async fn list_memories(persona_id: Option<String>) -> Result<Value, ApiError> {
    match persona_id {
        Some(id) if !id.is_empty() => {
            let path = format!("/memories?persona_id={id}");
            request("GET", &path, None).await
        }
        _ => request("GET", "/memories", None).await,
    }
}

#[command(rename_all = "camelCase")]
pub async fn remember(text: String, persona_id: Option<String>) -> Result<Value, ApiError> {
    let body = json!({ "text": text, "persona_id": persona_id });
    request("POST", "/memories", Some(&body)).await
}

#[command(rename_all = "camelCase")]
pub async fn delete_memory(memory_id: String) -> Result<Value, ApiError> {
    let path = format!("/memories/{memory_id}");
    request("DELETE", &path, None).await
}
