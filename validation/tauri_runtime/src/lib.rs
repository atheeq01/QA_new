//! Synthetic command dispatch using Tauri's MockRuntime, without a native webview.

use serde_json::{json, Value};
use tauri::{
    ipc::{CallbackFn, InvokeBody, InvokeResponseBody},
    test::{get_ipc_response, mock_builder, mock_context, noop_assets, MockRuntime, INVOKE_KEY},
    webview::InvokeRequest,
    AppHandle, Emitter, Listener, WebviewWindowBuilder,
};

#[tauri::command]
fn greet(name: String) -> String {
    format!("Hello {name}")
}

#[tauri::command]
fn notify(app: AppHandle<MockRuntime>, message: String) {
    app.emit("greeting-ready", message).expect("emit event");
}

fn dispatch(command: &str, payload: Value) -> Result<InvokeResponseBody, Value> {
    invoke(command, payload, None)
}

fn invoke(
    command: &str,
    payload: Value,
    events: Option<std::sync::mpsc::Sender<String>>,
) -> Result<InvokeResponseBody, Value> {
    let app = mock_builder()
        .invoke_handler(tauri::generate_handler![greet, notify])
        .build(mock_context(noop_assets()))
        .expect("build mock Tauri app");
    if let Some(sender) = events {
        app.once("greeting-ready", move |event| {
            sender
                .send(event.payload().to_owned())
                .expect("capture event");
        });
    }
    let window = WebviewWindowBuilder::new(&app, "main", Default::default())
        .build()
        .expect("build mock Tauri window");
    let origin = if cfg!(any(windows, target_os = "android")) {
        "http://tauri.localhost"
    } else {
        "tauri://localhost"
    };
    get_ipc_response(
        &window,
        InvokeRequest {
            cmd: command.into(),
            callback: CallbackFn(0),
            error: CallbackFn(1),
            url: origin.parse().expect("parse app origin"),
            body: InvokeBody::Json(payload),
            headers: Default::default(),
            invoke_key: INVOKE_KEY.into(),
        },
    )
}

pub mod commands {
    use super::*;
    pub fn greet(name: String) -> String {
        dispatch("greet", json!({ "name": name }))
            .expect("greet command should succeed")
            .deserialize::<String>()
            .expect("greet should return a string")
    }
}

pub fn rejects_unknown() -> bool {
    dispatch("unknown", json!({ "name": "Maya" })).err() == Some(json!("Command unknown not found"))
}

pub fn rejects_bad_payload() -> bool {
    dispatch("greet", json!({})).err()
        == Some(json!(
            "invalid args `name` for command `greet`: command greet missing required key name"
        ))
}

pub fn rejects_wrong_type() -> bool {
    dispatch("greet", json!({"name":42}))
        .err()
        .and_then(|value| {
            value.as_str().map(|text| {
                text.contains("invalid args `name` for command `greet`")
                    && text.contains("expected a string")
            })
        })
        .unwrap_or(false)
}

pub fn event_payload(message: String) -> String {
    let (tx, rx) = std::sync::mpsc::channel();
    invoke("notify", json!({"message":message}), Some(tx)).expect("notify command should succeed");
    let value = rx
        .recv_timeout(std::time::Duration::from_secs(2))
        .expect("receive event");
    serde_json::from_str(&value).expect("expected a string payload")
}
