#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod commands;
mod http_uds;

fn main() {
    eprintln!(
        "[transport] assistant API socket: {}",
        http_uds::socket_path().display()
    );
    tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .invoke_handler(tauri::generate_handler![
            commands::health,
            commands::diagnostics,
            commands::list_chats,
            commands::create_chat,
            commands::delete_chat,
            commands::get_history,
            commands::chat,
            commands::chat_stream,
            commands::list_personas,
            commands::get_persona,
            commands::save_persona,
            commands::delete_persona,
            commands::list_memories,
            commands::remember,
            commands::delete_memory,
        ])
        .run(tauri::generate_context!())
        .expect("failed to run assistant");
}
