# Isolated Tauri frontend harness

Use a separate test entrypoint with the pinned Tauri API 2.13.0. Install the approved fixtures before the frontend initializes, then point discovery and replay at that same entrypoint with `runtime` set to `tauri-mock`.

```js
import { installJourney } from './mock-harness.mjs';

const journey = installJourney({
  greet: { payload: { name: 'Maya' }, result: 'Hello Maya' },
}, { buildId: 'demo-v1' });
await import('./frontend-entry.mjs');
```

Replace the synthetic example with confirmed command contracts and your actual entry module. Each command supports one exact JSON object payload and a JSON result. Object key order is ignored. Array order matters. Use synthetic data and static field names because field names appear in evidence. Call `journey.reset()` before reusing a window.

For a reviewed build, supply the same identifier in the intake file. Set the command per scenario to exclude startup calls. For example, merge these fields into a complete intake with a corresponding `GREETING` criterion.

```json
{
  "runtime": "tauri-mock",
  "build_id": "demo-v1",
  "scenarios": [{
    "id": "GOOD",
    "requirement": "GREETING",
    "data": {"Name": "Maya"},
    "button": "Greet",
    "expected_command": "greet",
    "ipc_contract": {
      "payload": {"name": "string"},
      "result": "string",
      "rust_args": ["name"]
    },
    "expected": "Hello Maya"
  }]
}
```

The optional `ipc_contract` requires `expected_command`. Use nested JSON objects and arrays with leaves named `string`, `number`, `boolean` or `null`. Arrays must match in order and length. All matching calls after the click must have the reviewed payload and result shapes. The optional `rust_args` list names each payload key once in Rust argument order for [offline comparison](../../README.md#compare-ipc-examples). Older evidence without a result shape cannot satisfy a new contract.

Build and command checks remain optional for compatibility. With `build_id`, discovery and replay block if the marker lacks the reviewed ID or reports a different one. With `expected_command`, replay records the call count at the button's click event and requires the named command after that point by the visible assertion. The offline verifier repeats those checks against the log and checks that the saved cases match the digest embedded in the generated script. An unrelated background task could still send the same command during this interval.

Discovery checks the page's `window.__QA_TAURI__` marker. Replay checks it at startup and after the visible assertion. Without a named expectation, a completed case requires at least one successful mocked command, including calls made at startup. Event listen, emit and unlisten are supported separately and do not count as command coverage. Unknown commands, unsupported targeted events and payload mismatches block the journey even if the UI catches the error.

The case log records the API version, command names, argument shapes and result shapes. The report lists commands and links to the log. This page-owned marker is diagnostic. It cannot prove which UI action caused a call or authenticate the frontend. Native Rust behavior, OS permissions, window behavior, plugin fidelity and real event timing remain unverified.

## Browser regression test

Run `python -m pytest -q backend/app/tests/test_tauri_browser.py` from the project root with Chrome and Chromium installed. The test uses an ephemeral loopback server, a disposable session and a simulated review decision. It loads the real pinned JavaScript modules in the browser. No client target is involved.

All six buttons display the same greeting. Only the approved call should pass. The unknown command, wrong payload, absent call, different allowed command and harness replacement must each block with an IPC reason. The test checks missing harnesses, build mismatches, altered evidence and edited cases. Keep the harness installed for the entire single-page test. A reload or replacement invalidates the original marker.
