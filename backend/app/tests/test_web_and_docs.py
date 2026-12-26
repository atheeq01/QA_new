"""Tests for real Playwright & Selenium web adapters, FlaUI subprocess protocol, and Document Hub."""

from __future__ import annotations

import base64
import io
import json
import sys
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app.adapters.playwright_web import PlaywrightWebAdapter
from backend.app.adapters.selenium_web import SeleniumWebAdapter
from backend.app.adapters.wpf import WpfAdapter
from backend.app.ai.chat import ErpQaService
from backend.app.cases import Check, Step, TestCase
from backend.app.doc_hub import (
    add_document,
    export_cases_csv,
    extract_text,
    list_documents,
    list_stories,
    retrieve_context,
)
from backend.app.ui.server import create_app

_DEMO_HTML = """<!doctype html>
<html><head><meta charset="utf-8"><title>Customer List</title></head>
<body>
  <label for="name">Name</label>
  <input id="name" name="name" />
  <label for="phone">Phone</label>
  <input id="phone" name="phone" />
  <button id="save" type="button">Save</button>
  <div id="status"></div>
  <ul id="customers"></ul>
  <script>
    const buggy = location.search.includes('buggy=1');
    document.getElementById('save').onclick = async () => {
      const name = document.getElementById('name').value.trim();
      const phone = document.getElementById('phone').value.trim();
      if (!name) {
        document.getElementById('status').textContent = buggy ? 'Saved' : 'Name is required';
        return;
      }
      if (buggy) {
        await fetch('/api/customers?token=secret123', { method: 'POST' });
        document.getElementById('status').textContent = 'Error';
        return;
      }
      document.getElementById('status').textContent = 'Saved';
      const li = document.createElement('li');
      li.textContent = name + ' (' + phone + ')';
      document.getElementById('customers').appendChild(li);
    };
  </script>
</body></html>"""


@pytest.fixture(scope="module")
def demo_server():
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = _DEMO_HTML.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            body = b'{"error":"db failed"}'
            self.send_response(500)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{port}"
    server.shutdown()
    server.server_close()


def _web_case(engine: str = "playwright", case_id: str = "WEB-01") -> TestCase:
    return TestCase(
        id=case_id,
        title="Add a valid customer",
        requirement="REQ-01",
        app="web",
        engine=engine,  # type: ignore[arg-type]
        steps=[
            Step(action="fill", target="#name", value="Test Customer 001"),
            Step(action="fill", target="#phone", value="5550101"),
            Step(action="click", target="#save"),
        ],
        checks=[
            Check(type="visible_text", target="#status", equals="Saved"),
            Check(type="record_in_list", target="#customers", equals="Test Customer 001"),
        ],
        expected="Saved and listed",
    )


def test_playwright_web_inspect_pass_and_fail_api_capture(demo_server: str, tmp_path: Path):
    adapter = PlaywrightWebAdapter(target_url=demo_server, headless=True)
    controls = adapter.inspect()
    ids = {c.id for c in controls}
    assert "#name" in ids and "#phone" in ids and "#save" in ids

    passed = adapter.run_case(_web_case("playwright", "PW-PASS"), "ERP_Test", tmp_path / "pw_pass")
    assert passed.status == "PASS"
    assert (tmp_path / "pw_pass" / "PW-PASS.png").is_file()

    failed = adapter.run_case(
        _web_case("playwright", "PW-FAIL"),
        "ERP_Test",
        tmp_path / "pw_fail",
        target_url=f"{demo_server}/?buggy=1",
    )
    assert failed.status == "FAIL"
    assert failed.api_calls and failed.api_calls[0].status == 500
    assert "token=" not in failed.api_calls[0].url  # query string stripped


def test_selenium_web_inspect_pass_fail_and_blocked(demo_server: str, tmp_path: Path):
    adapter = SeleniumWebAdapter(target_url=demo_server, headless=True)
    controls = adapter.inspect()
    ids = {c.id for c in controls}
    assert "#name" in ids and "#phone" in ids and "#save" in ids

    passed = adapter.run_case(_web_case("selenium", "SEL-PASS"), "ERP_Test", tmp_path / "sel_pass")
    assert passed.status == "PASS"
    assert (tmp_path / "sel_pass" / "SEL-PASS.png").is_file()

    failed = adapter.run_case(
        _web_case("selenium", "SEL-FAIL"),
        "ERP_Test",
        tmp_path / "sel_fail",
        target_url=f"{demo_server}/?buggy=1",
    )
    assert failed.status == "FAIL"

    missing = TestCase(
        id="SEL-MISSING",
        title="Missing control",
        requirement="REQ-01",
        app="web",
        engine="selenium",
        steps=[Step(action="click", target="#does-not-exist")],
        checks=[Check(type="visible_text", target="#status", equals="Saved")],
        expected="Saved",
    )
    blocked = adapter.run_case(missing, "ERP_Test", tmp_path / "sel_block", timeout=2)
    assert blocked.status == "BLOCKED"

    with pytest.raises(ValueError):
        adapter.run_case(_web_case("selenium"), "prod", tmp_path)


def test_wpf_flaui_subprocess_protocol(tmp_path: Path):
    fake_runner = tmp_path / "fake_flaui.py"
    fake_runner.write_text(
        """
import json, sys, pathlib
args = sys.argv[1:]
mode = args[0]
if mode == "--inspect":
    print(json.dumps([{"id": "NameTextBox", "name": "Name", "type": "TextBox", "enabled": True}]))
    sys.exit(0)
if mode == "--run":
    kv = {args[i]: args[i+1] for i in range(1, len(args)-1, 2) if args[i].startswith("--")}
    assert kv.get("--app") == "ERP.exe"
    pathlib.Path(kv["--screenshot"]).write_bytes(b"PNG")
    out = {"caseId": "TC-1", "status": "PASS", "observed": "StatusText=Saved", "summary": "ok", "stepsLog": [{"action": "click", "target": "SaveButton", "status": "ok", "timestamp": "12:00:00"}]}
    pathlib.Path(kv["--out"]).write_text(json.dumps(out))
    sys.exit(0)
""",
        encoding="utf-8",
    )
    adapter = WpfAdapter(runner_cmd=[sys.executable, str(fake_runner)], app_target="ERP.exe")
    controls = adapter.inspect("ERP.exe")
    assert len(controls) == 1 and controls[0].id == "NameTextBox"

    case = TestCase(
        id="WPF-01",
        title="WPF create",
        requirement="REQ-01",
        app="wpf",
        engine="flaui",
        steps=[Step(action="click", target="SaveButton")],
        checks=[Check(type="visible_text", target="StatusText", equals="Saved")],
        expected="Saved",
    )
    res = adapter.run_case(case, "ERP_Test", tmp_path / "wpf_out")
    assert res.status == "PASS"
    assert res.steps_log and res.steps_log[0]["action"] == "click"


def test_doc_hub_extract_split_retrieve_and_csv(tmp_path: Path):
    db = tmp_path / "qa.sqlite"
    story_md = b"US-01 Add a customer\nAs a sales officer I want to add a customer.\n- Valid customer is saved\n\nUS-02 Search\nAs a sales officer I want to search.\n"
    add_document(db, "stories", "stories.md", story_md)
    assert len(list_documents(db)) == 1
    stories = list_stories(db)
    assert len(stories) == 2

    # Verify .docx extraction with pure stdlib
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(
            "word/document.xml",
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>Duplicate phone rejected</w:t></w:r></w:p></w:body></w:document>',
        )
    assert "Duplicate phone rejected" in extract_text("ba.docx", buf.getvalue())

    ctx = retrieve_context(["Unrelated header\n\nCustomer phone rules here"], "add a customer phone", 200)
    assert ctx.startswith("Customer phone rules here")

    csv_out = export_cases_csv(
        [
            TestCase(
                id="TC-CSV",
                title="=cmd|' /C calc'!A0",
                requirement="REQ-01",
                app="web",
                steps=[Step(action="click", target="#save")],
                checks=[Check(type="visible_text", target="#status", equals="Saved")],
                expected="Saved",
            )
        ]
    )
    assert "'=cmd" in csv_out  # formula injection neutralized

    # Test FastAPI document and export endpoints
    svc = ErpQaService(db_path=tmp_path / "svc.sqlite", reports_dir=tmp_path / "reports")
    client = TestClient(create_app(svc))
    resp = client.post(
        "/api/docs/upload",
        json={
            "kind": "stories",
            "name": "sample.md",
            "content_base64": base64.b64encode(story_md).decode("ascii"),
        },
    )
    assert resp.status_code == 200
    docs_state = client.get("/api/docs").json()
    assert len(docs_state["docs"]) == 1
    assert len(docs_state["stories"]) == 2
    assert client.get("/api/cases/export.csv").status_code == 200
    assert client.delete(f"/api/docs/{docs_state['docs'][0]['id']}").status_code == 200


def test_gemini_and_claude_providers_and_design_ui(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    import urllib.request
    from backend.app.ai.erp_draft import call_claude, call_gemini, detect_ai_providers, draft_cases
    from backend.app.cases import ControlInfo

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert detect_ai_providers() == {"gemini": False, "claude": False}

    monkeypatch.setenv("GEMINI_API_KEY", "fake-gem-key")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fake-claude-key")
    assert detect_ai_providers() == {"gemini": True, "claude": True}

    seen_requests = []

    class _FakeResp:
        def __init__(self, payload: dict):
            self._data = json.dumps(payload).encode("utf-8")

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def read(self):
            return self._data

    sample_draft = {
        "cases": [
            {
                "id": "TC-01",
                "title": "Valid customer",
                "requirement": "REQ-01",
                "app": "web",
                "engine": "playwright",
                "steps": [{"action": "click", "target": "#save"}],
                "checks": [{"type": "visible_text", "target": "#status", "equals": "Saved"}],
                "expected": "Saved",
            }
        ],
        "questions": [],
    }

    def fake_urlopen(req, timeout=60):
        seen_requests.append((req.full_url, {k.lower(): v for k, v in req.header_items()}))
        if "generativelanguage.googleapis.com" in req.full_url:
            assert "key=" not in req.full_url
            return _FakeResp({"candidates": [{"content": {"parts": [{"text": json.dumps(sample_draft)}]}}]})
        if "api.anthropic.com" in req.full_url:
            return _FakeResp({"content": [{"type": "text", "text": json.dumps(sample_draft)}]})
        raise AssertionError(f"Unexpected URL: {req.full_url}")

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

    assert json.loads(call_gemini("sys", "usr", json_mode=True))["cases"][0]["id"] == "TC-01"
    assert seen_requests[-1][1]["x-goog-api-key"] == "fake-gem-key"

    assert json.loads(call_claude("sys", "usr"))["cases"][0]["id"] == "TC-01"
    assert seen_requests[-1][1]["x-api-key"] == "fake-claude-key"
    assert seen_requests[-1][1]["anthropic-version"] == "2023-06-01"

    controls = [ControlInfo(id="#save", name="Save", type="Button", enabled=True)]
    res_g = draft_cases("REQ-01", controls, app="web", provider="gemini")
    res_c = draft_cases("REQ-01", controls, app="web", provider="claude")
    assert res_g.cases[0].id == "TC-01" and res_c.cases[0].id == "TC-01"

    # Verify UI serves strictly the 4 design nav items and no Ollama text
    svc = ErpQaService(db_path=tmp_path / "ui.sqlite", reports_dir=tmp_path / "reports")
    client = TestClient(create_app(svc))
    html = client.get("/").text
    for label in ("Chat", "New run", "Review cases", "Results"):
        assert label in html
    assert "data-view=\"docs\"" not in html
    assert "ollama" not in html.lower()

