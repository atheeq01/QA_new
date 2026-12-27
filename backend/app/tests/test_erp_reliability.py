"""Regression tests for ERP execution reliability fixes (Fixes 1-4 and review findings)."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app.adapters.playwright_web import PlaywrightWebAdapter
from backend.app.adapters.selenium_web import SeleniumWebAdapter
from backend.app.adapters.tauri import TauriAdapter
from backend.app.adapters.wpf import WpfAdapter
from backend.app.ai.chat import ErpQaService
from backend.app.ai.erp_draft import _parse_draft, draft_cases
from backend.app.cases import (
    Check,
    ControlInfo,
    Step,
    TestCase,
    build_run_variables,
    resolve_case_placeholders,
    suite_digest,
)
from backend.app.ui.server import create_app
from validation.demo_erp.app import create_server


def _start_demo_server(*, buggy: bool = False, silent_save: bool = False, save_delay: float = 0.0):
    server = create_server("127.0.0.1", 0, buggy=buggy, silent_save=silent_save, save_delay=save_delay)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{port}"


def _draft_and_approve(client: TestClient, session_id: str, engine: str, url: str) -> dict:
    draft = client.post(
        "/api/runs/draft",
        json={
            "session_id": session_id,
            "app": "web",
            "engine": engine,
            "ai_provider": "offline",
            "target_url": url,
            "test_db": "ERP_Test",
            "build_mode": "live",
        },
    )
    assert draft.status_code == 200, draft.text
    digest = draft.json()["current_digest"]
    approved = client.post(
        "/api/cases/approve",
        json={
            "session_id": session_id,
            "digest": digest,
            "confirm_test_database": True,
        },
    )
    assert approved.status_code == 200, approved.text
    return approved.json()


def _make_html_server(html_body: str):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            data = html_body.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{port}"


@pytest.mark.parametrize("engine", ["playwright", "selenium"])
def test_silent_save_fails_tc02_to_tc05(engine: str, tmp_path: Path):
    server, url = _start_demo_server(silent_save=True)
    try:
        svc = ErpQaService(db_path=tmp_path / "qa.sqlite", reports_dir=tmp_path / "reports")
        client = TestClient(create_app(svc))
        _draft_and_approve(client, f"silent-{engine}", engine, url)
        executed = client.post("/api/runs/execute", json={"session_id": f"silent-{engine}"})
        assert executed.status_code == 200, executed.text
        results = executed.json()["results"]
        assert len(results) == 6
        by_id = {r["case_id"]: r["status"] for r in results}
        assert by_id["TC-01"] == "PASS"
        assert by_id["TC-06"] == "PASS"
        for cid in ("TC-02", "TC-03", "TC-04", "TC-05"):
            assert by_id[cid] == "FAIL", f"{engine} {cid} should FAIL in silent-save mode, got {by_id[cid]}"
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize("engine", ["playwright", "selenium"])
def test_delayed_silent_save_fails_tc02_to_tc05(engine: str, tmp_path: Path):
    server, url = _start_demo_server(silent_save=True, save_delay=1.0)
    try:
        svc = ErpQaService(db_path=tmp_path / "qa.sqlite", reports_dir=tmp_path / "reports")
        client = TestClient(create_app(svc))
        _draft_and_approve(client, f"delayed-{engine}", engine, url)
        executed = client.post("/api/runs/execute", json={"session_id": f"delayed-{engine}"})
        assert executed.status_code == 200, executed.text
        results = executed.json()["results"]
        assert len(results) == 6
        by_id = {r["case_id"]: r["status"] for r in results}
        assert by_id["TC-01"] == "PASS"
        assert by_id["TC-06"] == "PASS"
        for cid in ("TC-02", "TC-03", "TC-04", "TC-05"):
            assert by_id[cid] == "FAIL", f"{engine} {cid} escaped delayed silent-save, got {by_id[cid]}"
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize("engine", ["playwright", "selenium"])
def test_clean_app_two_runs_pass_and_keep_separate_reports(engine: str, tmp_path: Path):
    server, url = _start_demo_server(buggy=False, silent_save=False)
    try:
        svc = ErpQaService(db_path=tmp_path / "qa.sqlite", reports_dir=tmp_path / "reports")
        client = TestClient(create_app(svc))
        session_id = f"clean-two-runs-{engine}"
        approved = _draft_and_approve(client, session_id, engine, url)
        digest_before = approved["current_digest"]

        run1 = client.post("/api/runs/execute", json={"session_id": session_id})
        assert run1.status_code == 200, run1.text
        r1 = run1.json()
        assert len(r1["results"]) == 6
        assert all(res["status"] == "PASS" for res in r1["results"]), r1["results"]
        run1_id = r1["latest_run_id"]
        assert run1_id
        assert r1["is_approved"] is True
        assert r1["current_digest"] == digest_before

        run2 = client.post("/api/runs/execute", json={"session_id": session_id})
        assert run2.status_code == 200, run2.text
        r2 = run2.json()
        assert len(r2["results"]) == 6
        assert all(res["status"] == "PASS" for res in r2["results"]), r2["results"]
        run2_id = r2["latest_run_id"]
        assert run2_id and run2_id != run1_id

        rep1_path = tmp_path / "reports" / session_id / run1_id / "report.html"
        rep2_path = tmp_path / "reports" / session_id / run2_id / "report.html"
        assert rep1_path.is_file()
        assert rep2_path.is_file()
        assert (tmp_path / "reports" / session_id / run1_id / "TC-01.png").is_file()
        assert (tmp_path / "reports" / session_id / run2_id / "TC-01.png").is_file()

        rep1_before = rep1_path.read_text(encoding="utf-8")
        rep2_before = rep2_path.read_text(encoding="utf-8")
        assert "{{" not in rep1_before
        assert "{{" not in rep2_before

        assert client.get(f"/api/reports/{session_id}/{run1_id}/report.html").status_code == 200
        assert client.get(f"/api/reports/{session_id}/{run2_id}/report.html").status_code == 200
        chat = client.post("/api/chat", json={"session_id": session_id, "text": "report"})
        assert f"/api/reports/{session_id}/{run2_id}/report.html" in chat.json()["messages"][-1]["text"]

        # Triage the OLDER run (run1) after run2 exists; run2 report must remain unchanged.
        triaged = client.post(
            "/api/results/TC-01/triage",
            json={"session_id": session_id, "run_id": run1_id, "decision": "expected_behaviour"},
        )
        assert triaged.status_code == 200, triaged.text
        assert rep2_path.read_text(encoding="utf-8") == rep2_before
        rep1_after = rep1_path.read_text(encoding="utf-8")
        assert rep1_after != rep1_before
        assert "expected behaviour" in rep1_after
    finally:
        server.shutdown()
        server.server_close()


def test_placeholders_reuse_tc05_steps_and_digest_stability():
    controls = [
        ControlInfo(id="NameTextBox", name="Name", type="Text box", enabled=True),
        ControlInfo(id="PhoneTextBox", name="Phone", type="Text box", enabled=True),
        ControlInfo(id="SaveButton", name="Save", type="Button", enabled=True),
        ControlInfo(id="CancelButton", name="Cancel", type="Button", enabled=True),
    ]
    draft = draft_cases("REQ-01", controls, app="web", engine="playwright", provider="offline")
    digest_before = suite_digest(draft.cases)
    vars_run = build_run_variables(sequence=42)
    resolved = resolve_case_placeholders(draft.cases, vars_run)

    assert suite_digest(draft.cases) == digest_before
    assert draft.cases[0].test_data["Name"] == "{{tc01_name}}"

    by_id = {c.id: c for c in resolved}
    assert by_id["TC-01"].test_data["Phone"].isdigit()
    assert by_id["TC-02"].test_data["Phone"].isdigit()
    assert by_id["TC-05"].test_data["Phone"].isdigit()
    assert by_id["TC-03"].test_data["Phone"] == "ABCDEF"
    assert by_id["TC-04"].test_data["Phone"] == by_id["TC-01"].test_data["Phone"]
    assert by_id["TC-06"].test_data["Name"] == by_id["TC-01"].test_data["Name"]

    # TC-05 must actually fill both Name and Phone to match its reported test_data.
    tc05_fills = [s for s in by_id["TC-05"].steps if s.action == "fill"]
    assert len(tc05_fills) == 2
    assert {s.value for s in tc05_fills} == {by_id["TC-05"].test_data["Name"], by_id["TC-05"].test_data["Phone"]}


def test_ai_placeholder_validation_rejects_hardcoded_customer_values():
    controls = [
        ControlInfo(id="NameTextBox", name="Name", type="Text box", enabled=True),
        ControlInfo(id="PhoneTextBox", name="Phone", type="Text box", enabled=True),
        ControlInfo(id="SaveButton", name="Save", type="Button", enabled=True),
    ]
    hardcoded = {
        "cases": [
            {
                "id": "TC-01",
                "title": "Add customer",
                "requirement": "REQ-01",
                "app": "web",
                "steps": [
                    {"action": "fill", "target": "NameTextBox", "value": "Alice Hardcoded"},
                    {"action": "fill", "target": "PhoneTextBox", "value": "5551234567"},
                    {"action": "click", "target": "SaveButton"},
                ],
                "checks": [{"type": "visible_text", "target": "StatusText", "equals": "Saved"}],
                "expected": "Saved",
            }
        ],
        "questions": [],
    }
    with pytest.raises(ValueError, match="hardcoded customer name"):
        _parse_draft(json.dumps(hardcoded), controls, "web", "playwright")

    hardcoded_phone = json.loads(json.dumps(hardcoded))
    hardcoded_phone["cases"][0]["steps"][0]["value"] = "{{tc01_name}}"
    with pytest.raises(ValueError, match="hardcoded valid phone"):
        _parse_draft(json.dumps(hardcoded_phone), controls, "web", "playwright")

    valid = json.loads(json.dumps(hardcoded_phone))
    valid["cases"][0]["steps"][1]["value"] = "{{tc01_phone}}"
    parsed = _parse_draft(json.dumps(valid), controls, "web", "playwright")
    assert len(parsed.cases) == 1


@pytest.mark.parametrize("adapter_cls", [PlaywrightWebAdapter, SeleniumWebAdapter])
def test_missing_list_unconfirmed_loading_and_busy_op_return_blocked(adapter_cls, tmp_path: Path):
    srv_missing, url_missing = _make_html_server(
        "<!doctype html><body data-op-state='idle' data-op-seq='0'><title>Customer List</title><p data-testid='StatusText'>Saved</p></body>"
    )
    srv_loading, url_loading = _make_html_server(
        "<!doctype html><body data-op-state='idle' data-op-seq='0'><title>Customer List</title><ul data-testid='CustomerGrid' data-loaded='false'></ul></body>"
    )
    srv_busy, url_busy = _make_html_server(
        "<!doctype html><body data-op-state='busy' data-op-seq='0'><title>Customer List</title><ul data-testid='CustomerGrid' data-loaded='true'></ul></body>"
    )
    srv_no_op, url_no_op = _make_html_server(
        "<!doctype html><body><title>Customer List</title><ul data-testid='CustomerGrid' data-loaded='true'></ul></body>"
    )
    try:
        adapter = adapter_cls(headless=True)
        case = TestCase(
            id="NEG-01",
            title="Check absence",
            requirement="REQ-01",
            app="web",
            steps=[Step(action="restart", target="MainWindow")],
            checks=[Check(type="record_not_in_list", target='[data-testid="CustomerGrid"]', equals="Ghost")],
            expected="Not in list",
        )
        assert adapter.run_case(case, "ERP_Test", tmp_path / "missing", target_url=url_missing, timeout=3).status == "BLOCKED"
        assert adapter.run_case(case, "ERP_Test", tmp_path / "loading", target_url=url_loading, timeout=3).status == "BLOCKED"
        assert adapter.run_case(case, "ERP_Test", tmp_path / "busy", target_url=url_busy, timeout=3).status == "BLOCKED"
        assert adapter.run_case(case, "ERP_Test", tmp_path / "no_op", target_url=url_no_op, timeout=3).status == "BLOCKED"
    finally:
        for s in (srv_missing, srv_loading, srv_busy, srv_no_op):
            s.shutdown()
            s.server_close()


@pytest.mark.parametrize("adapter_cls", [PlaywrightWebAdapter, SeleniumWebAdapter])
def test_visible_text_exact_case_sensitive_match(adapter_cls, tmp_path: Path):
    srv, url = _make_html_server(
        "<!doctype html><title>Customer List</title><p data-testid='StatusText'>Saved successfully</p>"
    )
    try:
        adapter = adapter_cls(headless=True)
        partial = TestCase(
            id="TXT-PART",
            title="Partial match should fail",
            requirement="REQ-01",
            app="web",
            steps=[Step(action="restart", target="MainWindow")],
            checks=[Check(type="visible_text", target='[data-testid="StatusText"]', equals="Saved")],
            expected="Exact Saved",
        )
        wrong_case = TestCase(
            id="TXT-CASE",
            title="Wrong case should fail",
            requirement="REQ-01",
            app="web",
            steps=[Step(action="restart", target="MainWindow")],
            checks=[Check(type="visible_text", target='[data-testid="StatusText"]', equals="saved successfully")],
            expected="Exact case",
        )
        assert adapter.run_case(partial, "ERP_Test", tmp_path / "part", target_url=url, timeout=3).status == "FAIL"
        assert adapter.run_case(wrong_case, "ERP_Test", tmp_path / "case", target_url=url, timeout=3).status == "FAIL"
    finally:
        srv.shutdown()
        srv.server_close()


@pytest.mark.parametrize(
    "adapter",
    [
        PlaywrightWebAdapter(simulated_mode="clean"),
        SeleniumWebAdapter(simulated_mode="clean"),
        TauriAdapter(simulated_mode="clean"),
        WpfAdapter(simulated_mode="clean"),
    ],
)
def test_unknown_runtime_check_blocked_in_all_simulated_adapters(adapter, tmp_path: Path):
    bad_check = Check.model_construct(type="nonexistent_check", target="StatusText", equals="Saved")
    case = TestCase.model_construct(
        id="UNK-SIM",
        title="Unknown check in sim",
        requirement="REQ-01",
        app="web",
        engine="auto",
        type="Positive",
        priority="High",
        preconditions=[],
        test_data={},
        steps=[Step(action="restart", target="MainWindow")],
        checks=[bad_check],
        expected="Saved",
        status="Approved",
    )
    res = adapter.run_case(case, "ERP_Test", tmp_path / "sim")
    assert res.status == "BLOCKED"
    assert "nonexistent_check" in res.summary


def test_tauri_adapter_discovers_and_resolves_controls_in_real_chromium(tmp_path: Path):
    from playwright.sync_api import sync_playwright

    server, url = _start_demo_server(buggy=False, silent_save=False)
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            page = browser.new_page()
            page.goto(url)
            adapter = TauriAdapter(cdp_url=url, page_factory=lambda _u: page)
            controls = adapter.inspect()
            ids = {c.id for c in controls}
            assert '[data-testid="NameTextBox"]' in ids
            assert '[data-testid="PhoneTextBox"]' in ids
            assert '[data-testid="SaveButton"]' in ids

            # Test both CSS selector checks and bare data-testid step targets.
            case = TestCase(
                id="TAURI-01",
                title="Add valid customer via Tauri selector normalization",
                requirement="REQ-01",
                app="tauri",
                steps=[
                    Step(action="fill", target="NameTextBox", value="Tauri Customer"),
                    Step(action="fill", target="PhoneTextBox", value="5559990001"),
                    Step(action="click", target="SaveButton"),
                ],
                checks=[
                    Check(type="visible_text", target="StatusText", equals="Saved"),
                    Check(type="record_in_list", target="CustomerGrid", equals="Tauri Customer"),
                ],
                expected="Saved",
            )
            res = adapter.run_case(case, "ERP_Test", tmp_path / "tauri_real")
            assert res.status == "PASS", res.summary
            browser.close()
    finally:
        server.shutdown()
        server.server_close()


def test_persisted_run_sequence_is_strictly_monotonic(tmp_path: Path):
    svc = ErpQaService(db_path=tmp_path / "seq.sqlite", reports_dir=tmp_path / "reports")
    s1 = svc._next_run_sequence()
    s2 = svc._next_run_sequence()
    s3 = svc._next_run_sequence()
    assert s1 < s2 < s3
    assert build_run_variables(s1)["tc01_phone"] != build_run_variables(s2)["tc01_phone"]


def test_app_js_sends_run_id_on_triage():
    js_path = Path(__file__).resolve().parents[1] / "ui" / "static" / "app.js"
    js_text = js_path.read_text(encoding="utf-8")
    assert "data-run=" in js_text
    assert "payload.run_id = btn.dataset.run" in js_text


def test_flaui_source_has_no_cs0136_shadowing_or_loose_loaded_check():
    cs_path = Path(__file__).resolve().parents[3] / "runners" / "wpf" / "Program.cs"
    cs_text = cs_path.read_text(encoding="utf-8")
    assert 'status.Contains("loaded"' not in cs_text
    assert "IsExactLoadedSignal" in cs_text
    assert "RefreshButton" in cs_text
    assert cs_text.count("var status =") == 1


def test_report_route_rejects_path_traversal(tmp_path: Path):
    svc = ErpQaService(db_path=tmp_path / "qa.sqlite", reports_dir=tmp_path / "reports")
    client = TestClient(create_app(svc))
    assert client.get("/api/reports/s1/..secret.html").status_code == 400
    assert client.get("/api/reports/s1/run1/..secret.html").status_code == 400
    assert client.get("/api/reports/..s1/run1/report.html").status_code == 400
    assert client.get("/api/reports/s1/..run1/report.html").status_code == 400
