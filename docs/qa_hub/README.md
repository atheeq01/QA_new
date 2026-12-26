# QA hub
1. `python app.py`, then open http://127.0.0.1:8765
2. Upload instructions, BA report and user stories (.txt .md .docx; .pdf needs `pip install pypdf`). Try `sample_story.md`.
3. Pick a story, draft, answer the doubts, tick the cases you approve, export CSV.

For smart drafts, run Ollama with a model installed (set `OLLAMA_MODEL` to choose one). Without it you get a basic draft from the story's bullet points.
Documents are saved in `hub.db` on your PC. Do not commit it.
## Check screens and run tests
`pip install playwright pywinauto pillow` (web and Tauri use your installed Chrome; set `BROWSER_CHANNEL=msedge` for Edge).
Targets: `http://...` web, `cdp:http://127.0.0.1:9222` Tauri test build started with `WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS=--remote-debugging-port=9222`, `window:Part of title` WPF.
Run only against a test database. Logs cover web requests only; WPF and Rust server calls are not captured.
