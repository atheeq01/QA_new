# Prompt for the coding agent

You are extending this project, a semi-automated QA tool for a WPF (C#) ERP and a Tauri (Rust) chatbot.

## Read first
README.md, app.py, runner.py, index.html, docs/SPRINTS.md, docs/DESIGN.md. Then tell me your plan and wait.

## What exists
- app.py: local server; uploads (txt, md, docx, pdf), story splitting, paragraph search, drafting with a local Ollama model, approve and run routes.
- runner.py: screen check and test run for web (Playwright), Tauri (CDP) and WPF (pywinauto); screenshot, logs, Git changed places.
- index.html: upload, check screen, draft, answer doubts, approve and run, CSV export, light and dark.

## Tested and not tested
Tested on Linux: web screen check, PASS, FAIL, BLOCKED, failed API log, upload, draft without a model.
NOT tested: WPF, Tauri, a real model, PDF, Windows. Verify these first and fix what breaks.

## Tasks
Follow docs/SPRINTS.md in order, one sprint at a time. Also:
1. WPF: check click, fill, select and reading text boxes, labels and DataGrid rows on the real ERP.
2. Add a "restart app" step so a check can prove the record was saved.
3. Require the user to confirm the test database before any run.
4. Read log files from paths the user gives; remove passwords and tokens.
5. HTML report: requirement, case, expected, observed, screenshot, log, possible cause marked unproven.
6. Chat screen as in docs/design/Chat.html, using the same functions.

## Rules
- No MCP. Keep it small: plain Python and plain HTML, CSS and JS.
- Run only cases the user approved. Never change an expected result to make a test pass.
- PASS only when every check was seen. A crash or missing control is BLOCKED.
- Never guess a business rule; ask the user.
- Keep company code and documents on this PC.
- The pages in docs/design/ are layout examples with made-up data, not features that exist.
- After each sprint, show what you ran, the output, and what you could not test.
