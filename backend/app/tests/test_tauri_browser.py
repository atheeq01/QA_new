"""Exercise mocked IPC in actual browsers using only a disposable loopback target."""

import json
from pathlib import Path
from uuid import uuid4

from backend.app.main import session
from backend.app.runner import run, verify_evidence
from backend.app.schemas.intake import Request
from validation.tauri.fixture import serve_journey


def test_browser_mocked_journey(tmp_path):
    buttons = {
        "GOOD": "Greet",
        "UNKNOWN": "Unknown",
        "BAD": "Mismatch",
        "NONE": "No call",
        "WRONG": "Other",
        "RESET": "Replace",
    }
    with serve_journey() as target:
        request = Request(
            repo=tmp_path,
            runtime="tauri-mock",
            build_id="demo-v1",
            role="tester",
            instructions="Check the synthetic mocked greeting.",
            criteria={"GREETING": "Display the greeting returned by mocked IPC."},
            target=target,
            non_destructive_buttons=list(buttons.values()),
            scenarios=[
                {
                    "id": key,
                    "requirement": "GREETING",
                    "data": {"Name": "Maya"},
                    "button": button,
                    "expected": "Hello Maya",
                    "expected_command": "greet",
                    "ipc_contract": {
                        "payload": {"name": "string"},
                        "result": "string",
                        "rust_args": ["name"],
                    },
                }
                for key, button in buttons.items()
            ],
        )
        thread = str(uuid4())
        review = session(tmp_path, thread, request)
        assert review["phase"] == "review", review
        assert session(tmp_path, thread) == review
        pending = review["pending"]
        # Simulate review only for this in-process synthetic test server.
        completed = session(
            tmp_path,
            thread,
            response={
                "ticket": pending["ticket"],
                "action": "approve",
                "digest": pending["digest"],
            },
        )
        assert completed["phase"] == "complete", completed
        attempt = Path(completed["attempt"])
        results = verify_evidence(attempt)
        assert results == completed["results"]
        assert {r["id"]: r["status"] for r in results} == {
            key: "passed" if key == "GOOD" else "blocked" for key in buttons
        }, results
        assert all(r["actual"] == "Hello Maya" for r in results)
        assert all("IPC" in r["details"] for r in results[1:])
        assert "changed" in results[-1]["details"]
        for blocked in results[1:]:
            assert "ipc" not in json.loads((attempt / blocked["log"]).read_bytes())
        log = json.loads((attempt / results[0]["log"]).read_bytes())
        greet = {
            "command": "greet",
            "shape": {"name": "string"},
            "resultShape": "string",
        }
        assert log["ipc"]["calls"] == [greet, greet]
        assert log["ipc_before_click"] == 1
        assert log["ipc"]["buildId"] == "demo-v1"
        log_path = attempt / results[0]["log"]
        original = log_path.read_bytes()
        for altered in [
            {**log, "ipc_before_click": 2},
            {
                **log,
                "ipc": {
                    **log["ipc"],
                    "calls": [greet, {**greet, "resultShape": "number"}],
                },
            },
            {
                **log,
                "ipc": {
                    **log["ipc"],
                    "calls": [greet, {**greet, "shape": {"name": "boolean"}}],
                },
            },
            {**log, "ipc": {**log["ipc"], "buildId": "demo-v2"}},
            {**log, "ipc": {**log["ipc"], "calls": [greet]}},
        ]:
            log_path.write_text(json.dumps(altered), encoding="utf-8")
            assert verify_evidence(attempt)[0]["status"] == "blocked"
        log_path.write_bytes(original)
        cases_path = attempt / "approved" / "cases.json"
        approved = cases_path.read_bytes()
        changed = json.loads(approved)
        del changed[0]["ipc_contract"]
        del changed[0]["expected_command"]
        cases_path.write_text(json.dumps(changed), encoding="utf-8")
        assert verify_evidence(attempt)[0]["status"] == "blocked"
        cases_path.write_bytes(approved)
        assert verify_evidence(attempt) == results
        report = (attempt / "report.html").read_text(encoding="utf-8")
        assert "Browser UI with mocked IPC" in report and "greet" in report
        assert "demo-v1" in report
        for path in ("/missing", "/different"):
            discovery = session(
                tmp_path,
                str(uuid4()),
                Request.model_validate(
                    {**request.model_dump(mode="json"), "target": target + path}
                ),
            )
            assert discovery["phase"] == "blocked", discovery

        # Reuse the standalone script on a page that lacks the marker.
        replay = run(attempt / "approved", target + "/missing", tmp_path / "replay")
        assert all(r["status"] == "blocked" and "IPC" in r["details"] for r in replay)
