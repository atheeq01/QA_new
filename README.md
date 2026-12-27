# QA Agent

A local QA tool with an ERP chat and review UI and a CLI for reviewing and replaying web form tests. The CLI uses Playwright MCP to observe accessible controls, LangGraph to pause for review and SQLite to save the session. A restricted renderer turns the reviewed cases into Playwright pytest files. CLI reruns require no model calls.

## Project layout

| Folder | Contents |
| --- | --- |
| [frontend/](frontend/) | Offline report pages, case components, CSS and a small template renderer |
| [backend/](backend/) | Python CLI, LangGraph workflow, schemas, browser adapters, pytest runner and tests |
| [docs/](docs/) | [Architecture and milestone plan](docs/PLAN.md), [ERP roadmap](docs/ERP%20QA%20agent%202-day%20roadmap%2C%20architecture%20and%20prompts.md) and [QA Hub prototype](docs/qa_hub/README.md) |
| [validation/](validation/) | Demo storefront, independent benchmark evaluator and Tauri test harness |
| [config/](config/) | Demo request and session limits |
| [scripts/](scripts/) | Cross-platform verification command |
| `data/sessions/` | Private SQLite checkpoints created at runtime |
| `runs/` | Generated cases, scripts, reports, screenshots and evidence archives |

## Install

Use Python 3.12, Node 22, npm and Chrome. From this directory on Windows PowerShell, run

```powershell
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install "./backend[test]"
npm ci --ignore-scripts
python -m playwright install chromium
```

On Linux, create and activate the environment with `python3.12 -m venv .venv` and `source .venv/bin/activate`, then use the same pip, npm and Playwright commands. Chrome is used for MCP discovery. Chromium or Chrome is used for replay. Keep the checkout in place and run commands from its root.

## Run the ERP demo and review UI

From the repository root, run these commands in separate activated terminals.

```sh
python validation/demo_erp/app.py
```

```sh
python -m backend.app.ui.server
```

Open the [QA UI](http://127.0.0.1:8000/). Start a new Web run with the Playwright engine, the Offline provider, target `http://127.0.0.1:8770/` and test database label `ERP_Test`. In Review, check the cases and confirm the displayed target and database before approving and executing. A live run uses the target, engine, database label and log paths from that review. Start a new review to change these settings. For the bundled demo, `ERP_Test` identifies the in-memory fixture. Restart the demo between suites for an empty customer list. Add `--buggy` to the demo command to allow duplicate phone numbers for a defect-detection run.

For the Windows WPF flow, build the [FlaUI runner](runners/wpf/README.md), set `QA_WPF_RUNNER` to the runner executable and supply the ERP executable as the run target or in `QA_WPF_APP`. Configure the ERP itself to use a test database before running.

For a negative-case regression, start the demo with `python validation/demo_erp/app.py --silent-save --save-delay 1`. TC-02 through TC-05 should fail even though the screen shows the expected messages. Each execution stores its report and screenshots in `runs/erp/<session_id>/<run_id>/`.

For web and Tauri absence checks, the test app must expose `data-op-state="idle"` on the body before the click. Increment `data-op-seq` after the operation finishes and return to idle. Without a sequence, the runner must observe `busy` followed by `idle`. Set `data-loaded="true"` on the list only after rendering fresh rows. Missing evidence produces `BLOCKED`. See the [WPF runner](runners/wpf/README.md) for the desktop equivalent.

## Run the local benchmark

```sh
python -m validation.evaluation.benchmark
```

The benchmark starts two temporary loopback servers. It uses supplied synthetic scenarios and simulates a review decision inside a disposable test session. It can only target the built-in demo. It runs the same generated tests on both builds, verifies the control values, screenshots and logs, and compares the generated scripts. Open `runs/benchmark/<timestamp>/index.html` or extract `evidence.zip` to share the offline comparison. Four failures on the intentionally broken build are expected. This measures detection on known examples, not autonomous defect discovery.

## Browse saved runs and inspect a Tauri project

Run `python -m backend.app.dashboard` and open [runs/dashboard.html](runs/dashboard.html). Rebuild after new attempts. Search by case ID, filter by outcome, expand case counts and follow the local report links. The dashboard rechecks stored results against evidence. Missing reports and inconsistent results are marked unverified. The history includes intentional failures and negative controls.

For a local source inventory and optional Git comparison, substitute your authorized paths and revisions in these examples.

```sh
python -m backend.app.dashboard --repo /path/to/tauri
python -m backend.app.dashboard --repo /path/to/tauri --base HEAD~1 --head HEAD --cases /path/to/approved/cases.json
```

- **Tauri source** lists candidate commands, registrations, frontend calls, event names and configuration locations in the working tree. The scanner skips hidden folders, common build outputs, dependencies and symbolic links. Dynamic names, aliases, macros and conditional compilation can produce missed or incorrect matches. Confirm findings before using them as contracts.
- **Git impact** requires Git and a worktree root. It compares two local commits without checking them out. It reads changed source on both sides, including deleted commands. Suggestions match a case's `expected_command` or an exact `candidate` path in its evidence. An entire file can match even when a different function changed. Inspect unmapped files manually. No tests are selected or run automatically.
- Source analysis limits include 512 KiB per file and 16 MiB total. Git mapping reads up to 256 unique changed source blobs. Filenames in the Git comparison must be UTF-8. Review incomplete matches separately.

The page is a local snapshot. Keep the `runs` directory private and preserve its layout for report links. The dashboard can contain filenames, command names, case IDs and local revision hashes. The existing CLI handles all approvals.

## Generate and run Rust library tests

This optional path requires Cargo, rustc and a linker. Use a trusted standalone Rust library with a conventional `src/lib.rs`. The [sample cases](validation/rust_demo/cases.json) call three public synchronous functions. Each case has an ID, a relative function path, positional arguments and an expected result. Values can be owned strings, booleans or integers within the signed 64-bit range. Use JSON null for an expected unit return.

```sh
python -m backend.app.cargo_runner prepare validation/rust_demo validation/rust_demo/cases.json
```

Inspect the printed review directory. Check `src/`, `Cargo.toml`, `tests.rs`, `cases.json` and the file hashes in `review.json`. Preparation only writes the review. To approve a trusted snapshot, substitute its path and digest in the next command.

```sh
python -m backend.app.cargo_runner execute "REVIEW_DIRECTORY" --digest DIGEST
python -m backend.app.dashboard
```

The runner checks the snapshot, builds a temporary library named `qa_target` and runs only the generated integration test with Cargo offline. It copies Rust sources up to 256 files and 8 MiB total. The simplified manifest omits project-specific build settings. The target must use Rust 2018, 2021 or 2024. Workspaces, root build scripts, path and Git dependencies, dev dependencies, custom root features, Tauri state injection and native frontend behavior remain outside this runner's scope.

For libraries with crates.io dependencies, supply the matching `Cargo.lock` in the project root. The [locked demo](validation/rust_ipc_demo/Cargo.toml) uses serde_json. Replace both occurrences of `rust_demo` in the prepare command with `rust_ipc_demo` to try it. Direct dependencies support `version`, `features` and `default-features`. The review digest includes the lockfile. Execution stages the available archives and index entries from the default crates.io sparse cache under Cargo home and verifies archive checksums before running `cargo test --offline --locked`. The lock may include packages for other platforms. Missing index entries or missing archives needed by the current build block execution. The tool never fetches missing crates. Inspect all locked dependencies because they can execute build scripts and procedural macros with host permissions.

**Native code runs with host permissions.** Offline Cargo and a temporary directory isolate build artifacts. Test code can still access host files and the network. Use an isolated machine for unfamiliar code. The review contains source and input data. Keep it private.

Each review allows one attempt. Inspect `attempt-1/report.html` and `cargo.log`. A compilation problem, timeout or incomplete test output blocks the suite. A test failure can be a mismatch or panic. After investigating, prepare a new review for another run. Exit codes are 0 for success, 1 for non-passing results and 2 for input or review errors.

## Test Tauri command dispatch

The [synthetic Rust app](validation/tauri_runtime/src/lib.rs) uses Tauri 2.13.1 with its `test` feature. Tauri registers commands, decodes JSON arguments and dispatches each invocation through `get_ipc_response` using MockRuntime. The five tests cover a successful greeting, unknown command, missing argument, wrong argument type and an event emitted by a command and received by a Rust listener. The runtime label comes from the reviewed Cargo package metadata and requires the Tauri test feature.

Provision the locked Rust crates and platform build tools first. On Linux the host also needs GTK 3 and WebKitGTK 4.1 development files. Check `pkg-config --modversion gtk+-3.0 webkit2gtk-4.1`. The runner passes through `PKG_CONFIG_PATH` and `LIBRARY_PATH` for nonstandard development directories. Use only trusted locations.

```sh
python -m backend.app.cargo_runner prepare validation/tauri_runtime validation/tauri_runtime/cases.json
```

Review the snapshot as described above. Use `execute` with its directory and digest to record a report. Run `python -m backend.app.dashboard` to refresh history. For regression testing, set `QA_TEST_TAURI_RUNTIME=1` before running `python scripts/check.py`. This opts into compiling the bundled synthetic fixture in a disposable workspace. The regular suite checks the review and cache handling without requiring GTK or WebKit.

The Tauri test runtime simulates the app and window. This checks Rust command dispatch and event delivery without a native webview. Production permissions, frontend listeners, WebView2, packaging and Windows remain separate acceptance work.

## Compare IPC examples

Use the [mock contract format](validation/tauri/README.md) with an explicit `rust_args` order. Supply the two completed attempt directories, each containing `approved/` and `results.json`.

```sh
python -m backend.app.ipc_compare "BROWSER_ATTEMPT" "CARGO_ATTEMPT"
```

This rechecks evidence without launching either target. It matches browser case IDs to Rust case IDs and compares the command name, ordered argument types and result type. An unmatched browser case or failed evidence check returns a nonzero exit code. Extra Rust cases are listed separately. Only scalar Rust examples are supported. A match does not establish identical values, a shared binary, command registration, event handling, permissions or native IPC transport.

## Review a session yourself

Start `python -m validation.demo_app.app clean` in one terminal. In another activated terminal run

```sh
python -m backend.app.main start config/demo.json
```

Review the returned JSON or open `runs/<thread_id>/<revision>/review.json`. The cases include the exact input values and expected outcomes. Use synthetic data only. The review digest binds the scope, observed page, cases and revision. To recover the pending decision after restarting the CLI, run `python -m backend.app.main show THREAD`.

Substitute the returned thread ID, pending ticket and digest in the applicable command.

```sh
python -m backend.app.main resume THREAD TICKET approve --digest DIGEST
python -m backend.app.main resume THREAD TICKET reject
python -m backend.app.main resume THREAD TICKET revise --changes changes.json
python -m backend.app.main resume THREAD TICKET answer --changes changes.json
python -m backend.app.main resume THREAD TICKET execute --digest DIGEST
python -m backend.app.main resume THREAD TICKET extend --changes limits.json
```

- Use `answer` for clarification and `revise` for review feedback. A changes file is a JSON object replacing `role`, `criteria` or the entire `scenarios` list. Each new decision has a fresh ticket.
- Approving generates tests. Only buttons explicitly listed in `non_destructive_buttons` run immediately. Any other button triggers a second permission decision. Use `execute` only after checking the effects on the target. A rejection stops the session.
- Limits in [config/limits.json](config/limits.json) are per session. For a paused session supply only increased ceilings, for example `{"graph_steps":150}`. Counters survive restarts. Costs use integer millionths of a dollar. Time is checked between nodes and bounded separately by browser and runner timeouts.
- Open `report.html` under the returned attempt path. The CLI exits nonzero for a blocked, rejected or paused run and for any non-passing result. A pending review is not a test pass.

## Replay after a restart

For a completed session, use the original checkout and thread ID. Inspect the previous report first. Repeating a form submission can repeat its effects.

```sh
python -m backend.app.main replay THREAD
python -m backend.app.main show THREAD
python -m backend.app.main resume THREAD TICKET execute --digest DIGEST
```

The first command requests a new decision. It does not open the target. Check the returned target, runtime, cases and attempt number. Use the **new** ticket and returned digest with `execute`, or use `resume THREAD TICKET reject` to stop. A previous ticket cannot authorize a new run.

Replay keeps the original suite, URL, runtime, limits and usage. It skips discovery, model calls and generation. A changed suite, script, manifest or occupied attempt folder blocks execution. Each completed attempt has a separate report under `runs/<thread>/<revision>/attempt-N/`. The `attempts` list in `show` includes result counts and paths for previous runs. Start a new review for changes to the target or expected results.

## Use an authorized web target

Copy [config/demo.json](config/demo.json) and replace its URL, scope, test data and criteria. Clear the demo button permissions. The current workflow covers a single page with labeled fields, one button per example, and exact visible text in a status, alert or heading. Give native selects their option values. Unknown or duplicated controls trigger clarification. The repository path provides local context. A few root documents and explicitly supplied plain-text BA or diff files provide candidate line references. No target code is loaded by the CLI.

For a Tauri 2 frontend, see [the separate browser harness](validation/tauri/README.md). Configure `runtime` as `tauri-mock` only after installing the approved fixtures in a test entrypoint. Supply the test URL to the CLI. Set `build_id` and each scenario’s `expected_command` to check the reviewed build and exclude startup calls. Native Rust, Windows dialogs and WebView2 are outside this browser run.

## Optional Gemini design

The default example uses no API key. For reviewed public data only, omit `scenarios`, set `use_gemini` to true and `classification` to `public`. Client work also requires explicit `client_consent`. Set `GOOGLE_API_KEY`, `QA_GEMINI_MODEL`, `QA_ALLOW_CLOUD=yes` and a conservative positive integer `QA_MAX_MICROUSD_PER_TOKEN` that covers the highest applicable input/output price. Disable tracing. Do not put keys in intake files. The model receives instructions, criteria, observed names and the schema. Check those inputs for sensitive content first. No automated redaction can guarantee safe disclosure. Cloud generation stays disabled for confidential and unclassified projects. Model output still requires review.

Local SQLite state, screenshots, snapshots, logs and scripts can contain entered or displayed data. Restrict access to `data/`, `runs/` and `.playwright-mcp/`. Use a disposable test account. Use isolated environments for untrusted sites.

## Verify

```sh
python scripts/check.py
```

See [the architecture plan](docs/PLAN.md) and [current handoff](CONTINUE.md).
