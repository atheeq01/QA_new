"""Exercise generated Tauri checks and evidence offline, without launching a browser."""

import base64
import hashlib
import json
import runpy
from unittest.mock import Mock

import pytest

from backend.app.runner import generate, verify_evidence

CALL = {"command": "greet", "shape": {"name": "string"}}
READY = {"version": "2.13.0", "calls": [], "blocked": False}
COMPLETED = {**READY, "calls": [CALL]}


@pytest.fixture
def check_ipc(tmp_path):
    approved = tmp_path / "approved"
    script = generate(
        [
            {
                "id": "IPC",
                "steps": [{"action": "click", "label": "Greet"}],
                "expected": "Hi",
            }
        ],
        approved,
        runtime="tauri-mock",
    )
    manifest = json.loads((approved / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["runtime"] == "tauri-mock"
    return runpy.run_path(str(script))["check_ipc"]


@pytest.mark.parametrize(
    "marker",
    [
        None,
        {},
        {**READY, "version": "1.0.0"},
        {**COMPLETED, "blocked": True},
    ],
    ids=["missing", "incomplete", "wrong-version", "caught-rejection"],
)
def test_unusable_harness_blocks_journey(check_ipc, marker):
    page = Mock()
    page.evaluate.return_value = marker
    with pytest.raises(RuntimeError):
        check_ipc(page, {})


def test_no_invocation_is_only_valid_before_completion(check_ipc):
    page = Mock()
    page.evaluate.return_value = READY
    record = {}
    check_ipc(page, record)
    with pytest.raises(RuntimeError):
        check_ipc(page, record, final=True)


def test_mocked_pass_requires_ipc_evidence(tmp_path, check_ipc):
    page = Mock()
    page.evaluate.return_value = COMPLETED
    record = {
        "id": "IPC",
        "status": "passed",
        "assertion_passed": True,
        "details": "Observed the approved result.",
        "actual": "Hi",
    }
    check_ipc(page, record, final=True)
    assert record["ipc"]["calls"] == [CALL]
    assert record["ipc"]["version"] == "2.13.0"

    evidence = tmp_path / "evidence"
    evidence.mkdir()
    png = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk"
        "+A8AAQUBAScY42YAAAAASUVORK5CYII="
    )
    (evidence / "case-IPC.png").write_bytes(png)
    record["screenshot_sha256"] = hashlib.sha256(png).hexdigest()
    (tmp_path / "pytest.xml").write_text(
        '<testsuite><testcase name="test_approved_case[IPC]"/></testsuite>',
        encoding="utf-8",
    )
    log = evidence / "case-IPC.json"
    log.write_text(json.dumps(record), encoding="utf-8")
    assert verify_evidence(tmp_path)[0]["status"] == "passed"

    del record["ipc"]
    log.write_text(json.dumps(record), encoding="utf-8")
    assert verify_evidence(tmp_path)[0]["status"] == "blocked"

    path = tmp_path / "approved" / "manifest.json"
    manifest = json.loads(path.read_bytes())
    del manifest["runtime"]
    path.write_text(json.dumps(manifest), encoding="utf-8")
    assert verify_evidence(tmp_path)[0]["status"] == "blocked"


def test_caught_ipc_error_overrides_visible_success(tmp_path, check_ipc, monkeypatch):
    runtime = check_ipc.__globals__
    browser = Mock()
    page = browser.new_context.return_value.new_page.return_value
    page.goto.return_value.status = 200
    page.evaluate.side_effect = [READY, {**COMPLETED, "blocked": True}]
    page.screenshot.return_value = b""
    visible = page.get_by_role.return_value.filter.return_value
    visible.all_inner_texts.return_value = ["Hi"]
    assertion = Mock()
    monkeypatch.setitem(runtime, "expect", assertion)
    record = {"activity": []}
    runtime["execute"](
        runtime["CASES"][0],
        browser,
        "http://localhost/",
        record,
        tmp_path / "case.json",
    )
    assertion.return_value.to_have_text.assert_called_once()
    assert record["status"] == "blocked"
    assert record["assertion_passed"] is False
    assert "ipc" not in record or not record["ipc"]["calls"]


@pytest.mark.parametrize("ready", [True, False])
def test_mcp_discovery_requires_ready_marker(ready):
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from backend.app.adapters.web import _require_mock

    session = AsyncMock()
    session.call_tool.return_value = SimpleNamespace(
        isError=False,
        content=[
            SimpleNamespace(
                text=f"### Result\n{json.dumps(ready)}\n### Ran Playwright code\ntrue"
            )
        ],
    )
    if ready:
        asyncio.run(_require_mock(session))
    else:
        with pytest.raises(RuntimeError):
            asyncio.run(_require_mock(session))
    assert session.call_tool.call_args.args[0] == "browser_evaluate"


def test_runtime_cannot_be_downgraded(tmp_path, check_ipc):
    from backend.app.runner import run

    with pytest.raises(PermissionError):
        run(
            tmp_path / "approved",
            "http://localhost",
            tmp_path / "run",
            metadata={"runtime": "web"},
        )


@pytest.mark.parametrize(
    "key,value",
    [
        ("build_id", ""),
        ("build_id", "bad\n"),
        ("expected_command", False),
        ("expected_command", None),
    ],
)
def test_malformed_ipc_expectations_rejected(tmp_path, key, value):
    with pytest.raises(ValueError):
        generate(
            [{"id": "A", "steps": [], "expected": "Hi", key: value}],
            tmp_path,
            runtime="tauri-mock",
        )


def test_build_mismatch_stops_before_interaction(check_ipc):
    page = Mock()
    page.evaluate.return_value = {**READY, "buildId": "demo-v2"}
    record = {}
    with pytest.raises(RuntimeError, match="build differs"):
        check_ipc(page, record, case={"build_id": "demo-v1"})
    assert record["status"] == "blocked"
