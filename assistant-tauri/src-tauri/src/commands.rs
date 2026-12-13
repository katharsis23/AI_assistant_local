//! Narrow Tauri commands: one per `AssistantClient` operation.
//!
//! Each command is a thin proxy to `http_uds::request`; validation and
//! orchestration stay in the Python facade. Arguments are camelCase on the
//! JavaScript side (Tauri's default rename) so the TypeScript client passes
//! `personaId`, `chatId`, ... unchanged.

use serde_json::{json, Value};
use tauri::command;

use crate::http_uds::{request, ApiError};

#[command(rename_all = "camelCase")]
pub fn health() -> Result<Value, ApiError> {
    request("GET", "/health", None)
}

#[command(rename_all = "camelCase")]
pub fn list_chats() -> Result<Value, ApiError> {
    request("GET", "/chats", None)
}

#[command(rename_all = "camelCase")]
pub fn create_chat(persona_id: String) -> Result<Value, ApiError> {
    request("POST", "/chats", Some(&json!({ "persona_id": persona_id })))
}

#[command(rename_all = "camelCase")]
pub fn delete_chat(chat_id: String) -> Result<Value, ApiError> {
    request("DELETE", &format!("/chats/{chat_id}"), None)
}

#[command(rename_all = "camelCase")]
pub fn get_history(chat_id: String, limit: Option<u32>) -> Result<Value, ApiError> {
    let limit = limit.unwrap_or(50);
    request("GET", &format!("/chats/{chat_id}/messages?limit={limit}"), None)
}

#[command(rename_all = "camelCase")]
pub fn chat(chat_id: Option<String>, persona_id: String, text: String) -> Result<Value, ApiError> {
    let body = json!({ "chat_id": chat_id, "persona_id": persona_id, "text": text });
    request("POST", "/chat", Some(&body))
}

#[command(rename_all = "camelCase")]
pub fn list_personas() -> Result<Value, ApiError> {
    request("GET", "/personas", None)
}

#[command(rename_all = "camelCase")]
pub fn get_persona(persona_id: String) -> Result<Value, ApiError> {
    request("GET", &format!("/personas/{persona_id}"), None)
}

#[command(rename_all = "camelCase")]
pub fn save_persona(persona: Value) -> Result<Value, ApiError> {
    let id = persona.get("id").and_then(Value::as_str).ok_or_else(|| {
        ApiError::new("invalid_request", "The persona has no id.")
    })?;
    request("PUT", &format!("/personas/{id}"), Some(&persona))
}

#[command(rename_all = "camelCase")]
pub fn delete_persona(persona_id: String) -> Result<Value, ApiError> {
    request("DELETE", &format!("/personas/{persona_id}"), None)
}

#[command(rename_all = "camelCase")]
pub fn list_memories(persona_id: Option<String>) -> Result<Value, ApiError> {
    match persona_id {
        Some(id) if !id.is_empty() => {
            request("GET", &format!("/memories?persona_id={id}"), None)
        }
        _ => request("GET", "/memories", None),
    }
}

#[command(rename_all = "camelCase")]
pub fn remember(text: String, persona_id: Option<String>) -> Result<Value, ApiError> {
    request("POST", "/memories", Some(&json!({ "text": text, "persona_id": persona_id })))
}

#[command(rename_all = "camelCase")]
pub fn delete_memory(memory_id: String) -> Result<Value, ApiError> {
    request("DELETE", &format!("/memories/{memory_id}"), None)
}
