//! Synthetic Rust counterpart to the browser's mocked greeting.

pub mod commands {
    const CONFIG: &str = r#"{"greeting":"Hello"}"#;

    pub fn greet(name: String) -> String {
        let config: serde_json::Value =
            serde_json::from_str(CONFIG).expect("valid greeting config");
        let greeting = config["greeting"].as_str().expect("string greeting");
        format!("{greeting} {name}")
    }
}
