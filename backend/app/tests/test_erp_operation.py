"""Focused regressions for web operation completion and list loading."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.app.adapters.playwright_web import (
    PlaywrightWebAdapter,
    _confirmed_click,
    _wait_for_operation_complete,
)
from backend.app.adapters.selenium_web import SeleniumWebAdapter
from backend.app.adapters.tauri import TauriAdapter
from backend.app.ai.erp_draft import draft_cases
from backend.app.cases import (
    Check,
    Step,
    TestCase,
    build_run_variables,
    resolve_case_placeholders,
)
from backend.app.tests.test_erp_reliability import _make_html_server, _start_demo_server


def _reader(states):
    values = iter(states)
    return lambda: next(values, states[-1])


def test_static_idle_without_sequence_blocks_delayed_save():
    page = _reader([("idle", None)])
    with pytest.raises(RuntimeError, match="could not be confirmed"):
        _wait_for_operation_complete(page, None, seconds=0.05, require_transition=True)


def test_busy_to_idle_without_sequence_is_accepted():
    page = _reader([("busy", None), ("idle", None)])
    _wait_for_operation_complete(page, None, seconds=0.2, require_transition=True)


def test_restart_only_static_idle_remains_supported():
    page = _reader([("idle", None)])
    _wait_for_operation_complete(page, None, seconds=0.05, require_transition=False)


@pytest.mark.parametrize(
    ("style", "expected"), [("height:0", "PASS"), ("display:none", "BLOCKED")]
)
def test_selenium_empty_list_distinguishes_loaded_from_hidden(
    tmp_path: Path, style, expected
):
    server, url = _make_html_server(
        "<body data-op-state='idle' data-op-seq='1'>"
        f"<ul data-testid='CustomerGrid' data-loaded='true' style='{style}'></ul></body>"
    )
    try:
        case = TestCase(
            id="TC-02-empty",
            title="empty list",
            requirement="REQ-01",
            app="web",
            steps=[Step(action="restart", target="MainWindow")],
            checks=[
                Check(
                    type="record_not_in_list",
                    target='[data-testid="CustomerGrid"]',
                    equals="Ghost",
                )
            ],
            expected="Ghost absent",
        )
        result = SeleniumWebAdapter(headless=True).run_case(
            case, "ERP_Test", tmp_path, target_url=url, timeout=5
        )
        assert result.status == expected, result.summary
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize("adapter_cls", [PlaywrightWebAdapter, SeleniumWebAdapter])
@pytest.mark.parametrize("restart", [False, True])
def test_cancel_with_static_idle_cannot_prove_absence(
    adapter_cls, tmp_path, monkeypatch, restart
):
    from validation.demo_erp import app

    # The application exposes an old idle marker throughout a real delayed write.
    html = app.PAGE_TEMPLATE.replace(' data-op-seq="0"', "").replace(
        'document.body.dataset.opState = "busy";', ""
    )
    # Never send a completion sequence, even after the request returns.
    html = html.replace("document.body.dataset.opSeq =", "const unused =")
    monkeypatch.setattr(app, "PAGE_TEMPLATE", html)
    server, url = _start_demo_server(silent_save=True, save_delay=1)
    try:
        adapter = adapter_cls(target_url=url)
        draft = draft_cases(
            "Customer", adapter.inspect(), app="web", provider="offline"
        )
        case = resolve_case_placeholders(draft.cases, build_run_variables())[4]
        if restart:
            case.steps.append(Step(action="restart", target="MainWindow"))
        result = adapter.run_case(case, "ERP_Test", tmp_path)
        assert result.status == "BLOCKED", result.summary
        assert "completion" in result.summary
        assert server.customers == [
            {"name": case.test_data["Name"], "phone": case.test_data["Phone"]}
        ]
    finally:
        server.shutdown()
        server.server_close()


def test_tauri_customer_suite_reuses_single_page(tmp_path):
    from playwright.sync_api import sync_playwright

    server, url = _start_demo_server()
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            page = browser.new_page()
            page.goto(url)
            adapter = TauriAdapter(page_factory=lambda _: page)
            draft = draft_cases(
                "Customer", adapter.inspect(), app="tauri", provider="offline"
            )
            cases = resolve_case_placeholders(draft.cases, build_run_variables())
            results = [adapter.run_case(c, "ERP_Test", tmp_path) for c in cases]
            assert [r.status for r in results] == ["PASS"] * 6, results
            assert len(server.customers) == 1
            browser.close()
    finally:
        server.shutdown()
        server.server_close()


def test_selenium_tc02_on_clean_empty_database(tmp_path):
    server, url = _start_demo_server()
    try:
        adapter = SeleniumWebAdapter(target_url=url)
        draft = draft_cases(
            "Customer", adapter.inspect(), app="web", provider="offline"
        )
        case = resolve_case_placeholders(draft.cases, build_run_variables())[1]
        result = adapter.run_case(case, "ERP_Test", tmp_path)
        assert result.status == "PASS", result.summary
        assert server.customers == []
    finally:
        server.shutdown()
        server.server_close()


def test_preexisting_busy_cannot_prove_click_finished():
    with (
        pytest.raises(RuntimeError, match="idle"),
        _confirmed_click(_reader([("busy", 1), ("idle", 2)]), True),
    ):
        pytest.fail("must not click while another operation is busy")


@pytest.mark.parametrize("adapter_cls", [PlaywrightWebAdapter, SeleniumWebAdapter])
def test_duplicate_grids_cannot_prove_absence(adapter_cls, tmp_path):
    server, url = _make_html_server(
        '<body data-op-state="idle"><ul class="grid" data-loaded="true"></ul>'
        '<ul class="grid" data-loaded="true"><li>Ghost</li></ul></body>'
    )
    try:
        case = TestCase(
            id="AMB-01",
            title="Ambiguous grid",
            requirement="REQ-01",
            app="web",
            steps=[Step(action="restart", target="MainWindow")],
            checks=[Check(type="record_not_in_list", target=".grid", equals="Ghost")],
            expected="Not in list",
        )
        result = adapter_cls(target_url=url).run_case(case, "ERP_Test", tmp_path)
        assert result.status == "BLOCKED" and "ambiguous" in result.summary
    finally:
        server.shutdown()
        server.server_close()
