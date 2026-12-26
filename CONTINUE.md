# QA agent handoff

The user authorized implementation using Luna and Sol. [README.md](README.md) covers installation, approval, evidence and replay. [Plan v2](docs/PLAN.md) describes the intended milestones. No Git repository was initialized.

## Project organization

Offline report templates, CSS and reusable rows now live in `frontend/src/`. The backend and benchmark share `frontend/render.py`. Run `python scripts/check.py` from the root. Existing session and evidence paths are unchanged.

## Verified on Linux

- M0–M1 demo, CLI intake, SQLite-backed LangGraph sessions, review and resume, privacy gates, loop and cost checks. Gemini policy and accounting use an offline stub. No paid calls.
- M2–M6 web slice with Playwright MCP discovery, case validation, approval, native pytest generation, isolated Chromium replay, evidence rechecks and HTML reports. The browser workflow supports single-page form examples. The Tauri 2 mock harness has Node tests for exact calls, unknown commands, mismatches, resets and events.
- 76 Python tests passed with `QA_TEST_TAURI_RUNTIME=1`, 12 Node tests passed, Ruff and dependency checks passed. The [latest benchmark](runs/benchmark/20261222T092013797023Z/index.html) detected all four planted defects. It used predefined synthetic scenarios and a simulated decision in a disposable session. Both builds ran identical scripts. Clean 10/10, buggy 6 passed and 4 expected failures. Verified 74 local report links, 20 screenshots and ZIP integrity.
- A separate ordinary demo session remains at case review. Its ID is `19c02fc7-7f0f-4886-b453-9df050455692`. Start the clean demo before resuming. No user approval has been recorded for those cases.

## Tauri follow-up

The [mock harness](validation/tauri/README.md), MCP discovery and generated pytest now check mocked IPC. Replay requires a successful command and an unblocked harness. The evidence verifier checks the script hash, runtime and IPC record. Optional `build_id` and scenario `expected_command` fields bind review to the advertised build and require the named command after the click. Without a named expectation startup calls still count. Background activity can also trigger commands.

The [synthetic Chromium run](runs/tauri-synthetic/f892d5f0-92bc-4bf1-b5de-8b3ddea3b3fa/mocked/report.html) exercised MCP discovery, saved review, simulated approval, replay and evidence checks on Linux. The valid greeting passed. Unknown commands, mismatches, no call, a different allowed command and replacing the harness all blocked despite identical visible success and a successful startup call. Build mismatch and evidence edits were also tested. A [second run without the harness](runs/tauri-synthetic/f892d5f0-92bc-4bf1-b5de-8b3ddea3b3fa/missing/report.html) blocked all six. Both reports and the archived evidence were verified. All previously restricted browser tests ran successfully.

## Replay after restart

[CLI replay](README.md#replay-after-a-restart) uses the completed session's target, reviewed suite and cumulative budget. It asks for a fresh decision for every repeat. The session tracks attempt paths and counts. A missing or changed suite, a stale ticket or an occupied attempt directory cannot trigger another submission.

A disposable synthetic Tauri session passed in [attempt 1](runs/tauri-synthetic/f5d488aa-8a26-478e-a77d-f5d67d55fe5c/attempt-1/report.html) and [attempt 2](runs/tauri-synthetic/f5d488aa-8a26-478e-a77d-f5d67d55fe5c/attempt-2/report.html). Each CLI command ran in a new process. The second run used the identical generated script with discovery and model proposals disabled. Verified both reports, 16 links and [ZIP integrity](runs/tauri-synthetic/f5d488aa-8a26-478e-a77d-f5d67d55fe5c.zip). Decisions were simulated for the loopback fixture only.

## Offline dashboard and project analysis

[Run history](runs/dashboard.html) lists 23 saved attempts with search, outcome filters and case details. Two early benchmark records lack the current finding field. Their statuses agree but they remain unverified under strict comparison. The [synthetic comparison example](runs/dashboard-example.html) uses a disposable two-commit Git fixture for source and impact views. Verified all 18 report links and exercised Chromium desktop and mobile controls. No client source was used.

[Dashboard usage](README.md#browse-saved-runs-and-inspect-a-tauri-project) covers the lexical Tauri inventory and Git regression suggestions. The inventory scans the working tree. Git impact reads changed file versions from both commits. These are advisory matches. Cargo now compiles the separate dependency-free fixture. Real Tauri runtime contract validation remains open.

## Rust function checks

The [Cargo runner](README.md#generate-and-run-rust-library-tests) prepares a snapshot and generates Rust tests for explicit review. The [demo report](runs/cargo/80e32b4b-3d0f-42fe-b18b-cc62d19f8048/attempt-1/report.html) passed three assertions with the Linux Rust toolchain. Verified all ten report links, the dashboard entry, intentional mismatch, compile error, digest rejection, modified source and log, build script rejection, and attempt reuse protection. The source tree remained unchanged. The runner uses temporary build files and native host permissions. Use trusted libraries and dependencies only.

## Locked dependencies and IPC examples

A separate [Rust demo](validation/rust_ipc_demo) compiled with checksummed crates from the offline cache. Verified the [Cargo result](runs/cargo/12bc016b-ec85-4085-b9d5-d7e0ef0bbfac/attempt-1/report.html) against the [mocked browser result](runs/tauri-synthetic/3599f4fe-2634-494f-bd74-0eeb5720d2a5/contract/report.html) using [ipc_compare](README.md#compare-ipc-examples). The [comparison](runs/tauri-synthetic/3599f4fe-2634-494f-bd74-0eeb5720d2a5/comparison.json) matched the GOOD greeting command and example types. The browser decision was simulated in a disposable local session. Neither run used a real Tauri app. Tests covered missing cache, altered lockfiles and mismatched argument and result types. The system has runtime libraries but no system-wide GTK 3 or WebKitGTK 4.1 development packages.

## Tauri Rust dispatcher

[MockRuntime integration](README.md#test-tauri-command-dispatch) ran on Linux with Tauri 2.13.1. I staged development files from checksum-verified Ubuntu packages in a temporary directory and used the installed shared libraries. They were not installed system-wide. Use a provisioned build host for durable reruns. The [five-case report](runs/cargo/cf1231d8-dbe9-4fca-bb66-18512158cd48/attempt-1/report.html) covers greeting, three rejected requests and a command-to-Rust-listener event. [Paired evidence](runs/cargo/cf1231d8-dbe9-4fca-bb66-18512158cd48/evidence.zip) includes an independent browser run. The GOOD example matched by name and types. Verified 21 report links, the dashboard entry and archive integrity. No native window was created.

## Next action

Verify the real Tauri frontend on a Windows test host after its path, test URL, authorized journey and IPC contracts are available. This workspace had no identified Tauri target. Browser mocks do not verify native Rust, Windows or CDP. Live Gemini remains unverified. Keep the review gate, and avoid real credentials in local evidence. Selenium, compiler-backed analysis, production WebView2 testing and WPF remain deferred.
