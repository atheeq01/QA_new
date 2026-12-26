//! Synthetic commands for exercising generated Rust tests without Tauri.

pub mod commands {
    pub fn greet(name: String) -> String {
        format!("Hello, {name}!")
    }

    pub fn add(left: i32, right: i32) -> i32 {
        left + right
    }

    pub fn invert(value: bool) -> bool {
        !value
    }
}
