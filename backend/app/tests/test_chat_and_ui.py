"""Tests for SQLite-persisted QA chat flow and FastAPI local web UI."""

from unittest.mock import Mock

from fastapi.testclient import TestClient

from backend.app.adapters.wpf import WpfAdapter
from backend.app.ai.chat import ErpQaService
from backend.app.ui.server import create_app


def _make_client(tmp_path):
    svc = ErpQaService(
        db_path=tmp_path / "erp_qa.sqlite",
        reports_dir=tmp_path / "reports",
    )
    return TestClient(create_app(svc)), svc


def test_chat_ok_never_approves_cases(tmp_path):
    client, _ = _make_client(tmp_path)
    r1 = client.post("/api/chat", json={"session_id": "s1", "text": "check screen"})
    assert r1.status_code == 200
    assert r1.json()["active_case_count"] == 6

    r2 = client.post("/api/chat", json={"session_id": "s1", "text": "ok"})
    assert r2.status_code == 200
    assert r2.json()["is_approved"] is False
    assert "cannot approve" in r2.json()["messages"][-1]["text"].lower()


def test_edit_invalidates_approval_and_full_flow(tmp_path):
    client, _ = _make_client(tmp_path)

    # Serve HTML UI
    home = client.get("/")
    assert home.status_code == 200
    assert "ERP QA" in home.text

    # Draft from New run
    draft = client.post(
        "/api/runs/draft",
        json={
            "session_id": "s2",
            "app": "wpf",
            "requirement_file": "requirements/customer.md",
            "compare_changes": "HEAD~1 to HEAD",
            "test_db": "ERP_Test",
            "build_mode": "buggy",
        },
    )
    assert draft.status_code == 200
    digest = draft.json()["current_digest"]
    assert draft.json()["active_case_count"] == 6

    # Refuse run before approval
    unapproved = client.post("/api/runs/execute", json={"session_id": "s2", "build_mode": "buggy"})
    assert unapproved.status_code == 403

    # Approve exact digest
    approved = client.post("/api/cases/approve", json={"session_id": "s2", "digest": digest})
    assert approved.status_code == 200
    assert approved.json()["is_approved"] is True
    assert client.post("/api/runs/execute", json={"session_id": "s2", "build_mode": "live"}).status_code == 403

    # Edit invalidates approval
    edited = client.post(
        "/api/cases/TC-01/edit",
        json={"session_id": "s2", "patch": {"expected": "Saved and shown at top"}},
    )
    assert edited.status_code == 200
    assert edited.json()["is_approved"] is False

    # Re-approve updated digest
    new_digest = edited.json()["current_digest"]
    assert new_digest != digest
    reapproved = client.post("/api/cases/approve", json={"session_id": "s2", "digest": new_digest})
    assert reapproved.status_code == 200
    assert reapproved.json()["is_approved"] is True

    # Run on buggy demo build
    executed = client.post("/api/runs/execute", json={"session_id": "s2", "build_mode": "buggy"})
    assert executed.status_code == 200
    results = executed.json()["results"]
    assert any(r["status"] == "FAIL" for r in results)

    # Triage failure as app bug
    fail_id = next(r["case_id"] for r in results if r["status"] == "FAIL")
    triaged = client.post(
        f"/api/results/{fail_id}/triage",
        json={"session_id": "s2", "decision": "app_bug"},
    )
    assert triaged.status_code == 200

    # Serve generated HTML report
    report = client.get("/api/reports/s2/report.html")
    assert report.status_code == 200
    assert "Bug Reports" in report.text


def test_live_approval_requires_confirmation_and_binds_run_scope(tmp_path):
    adapter = Mock(wraps=WpfAdapter(simulated_mode="clean"))
    service = ErpQaService(
        db_path=tmp_path / "erp_qa.sqlite",
        reports_dir=tmp_path / "reports",
        wpf_adapter=adapter,
    )
    client = TestClient(create_app(service))
    scope = {
        "session_id": "live-review",
        "app": "wpf",
        "ai_provider": "offline",
        "target_url": "test-erp.exe",
        "test_db": "ERP_Test",
        "build_mode": "live",
    }
    draft = client.post("/api/runs/draft", json=scope)
    assert draft.status_code == 200
    approval = {"session_id": scope["session_id"], "digest": draft.json()["current_digest"]}
    assert client.post("/api/cases/approve", json=approval).status_code == 400
    assert client.post("/api/runs/execute", json={"session_id": scope["session_id"]}).status_code == 403

    other_target = client.post("/api/runs/draft", json={**scope, "target_url": "other-erp.exe"})
    assert other_target.status_code == 200
    assert other_target.json()["current_digest"] != approval["digest"]
    approval["confirm_test_database"] = True
    assert client.post("/api/cases/approve", json=approval).status_code == 400
    approval["digest"] = other_target.json()["current_digest"]
    assert client.post("/api/cases/approve", json=approval).json()["is_approved"] is True

    for override in (
        {"target_url": "test-erp.exe"},
        {"test_db": "Other_Test"},
        {"engine": "selenium"},
        {"log_paths": ["other.log"]},
        {"build_mode": "clean"},
    ):
        result = client.post("/api/runs/execute", json={"session_id": scope["session_id"], **override})
        assert result.status_code == 403
    adapter.run_case.assert_not_called()

    executed = client.post("/api/runs/execute", json={"session_id": scope["session_id"]})
    assert executed.status_code == 200
    assert adapter.run_case.call_count == 6
