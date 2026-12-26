"""Tests for WPF FlaUI adapter and Tauri CDP adapter."""

from types import SimpleNamespace

import pytest

from backend.app.adapters.tauri import TauriAdapter
from backend.app.adapters.wpf import WpfAdapter
from backend.app.cases import Check, Step, TestCase


def _case(app: str = "wpf", case_type: str = "Positive", title: str = "Add a valid customer") -> TestCase:
    return TestCase(
        id="TC-01",
        title=title,
        requirement="REQ-01",
        app=app,  # type: ignore[arg-type]
        type=case_type,  # type: ignore[arg-type]
        steps=[Step(action="click", target="SaveButton")],
        checks=[Check(type="visible_text", target="StatusText", equals="Saved")],
        expected="Saved",
    )


def test_wpf_simulated_clean_passes(tmp_path):
    adapter = WpfAdapter(simulated_mode="clean")
    result = adapter.run_case(_case(), "ERP_Test", tmp_path)
    assert result.status == "PASS"
    assert result.screenshot and (tmp_path / result.screenshot).is_file()


def test_wpf_simulated_buggy_detects_duplicate(tmp_path):
    adapter = WpfAdapter(simulated_mode="buggy")
    result = adapter.run_case(_case(case_type="Duplicate", title="Reuse a phone number"), "ERP_Test", tmp_path)
    assert result.status == "FAIL"
    assert result.api_calls
    assert result.api_calls[0].status == 201


def test_wpf_rejects_production_db(tmp_path):
    adapter = WpfAdapter(simulated_mode="clean")
    with pytest.raises(ValueError, match="Test database is required"):
        adapter.run_case(_case(), "production", tmp_path)


def test_wpf_missing_runner_is_blocked(tmp_path):
    adapter = WpfAdapter(runner_cmd=["nonexistent_wpf_runner_binary_xyz"])
    result = adapter.run_case(_case(), "ERP_Test", tmp_path)
    assert result.status == "BLOCKED"


def test_wpf_reads_and_redacts_log_files(tmp_path):
    log_file = tmp_path / "app.log"
    log_file.write_text("INFO password=topsecret\nERROR failed for bob@corp.com\n", encoding="utf-8")
    adapter = WpfAdapter(simulated_mode="clean")
    result = adapter.run_case(_case(), "ERP_Test", tmp_path, log_paths=[str(log_file)])
    combined = " ".join(entry.message for entry in result.logs)
    assert "topsecret" not in combined
    assert "bob@corp.com" not in combined


class _FakeLocator:
    def __init__(self, text: str = "Saved"):
        self.first = self
        self._text = text

    def click(self, timeout: int = 0):
        pass

    def fill(self, value: str, timeout: int = 0):
        pass

    def inner_text(self, timeout: int = 0) -> str:
        return self._text


class _FakePage:
    def __init__(self, text: str = "Saved", fail_status: int | None = None):
        self._text = text
        self._fail_status = fail_status
        self._handlers: dict = {}

    def on(self, event: str, fn):
        self._handlers[event] = fn

    def locator(self, selector: str):
        if self._fail_status and "response" in self._handlers:
            resp = SimpleNamespace(
                status=self._fail_status,
                url="http://127.0.0.1/api/customers",
                request=SimpleNamespace(method="POST"),
                text=lambda: "500 error",
            )
            self._handlers["response"](resp)
        return _FakeLocator(self._text)

    def screenshot(self, path: str):
        from pathlib import Path

        Path(path).write_bytes(b"PNG")

    def reload(self, timeout: int = 0):
        pass

    def title(self) -> str:
        return "Customer List"


def test_tauri_adapter_captures_failed_api_call(tmp_path):
    page = _FakePage(text="Error", fail_status=500)
    adapter = TauriAdapter(page_factory=lambda _url: page)
    result = adapter.run_case(_case(app="tauri"), "ERP_Test", tmp_path)
    assert result.status == "FAIL"
    assert result.status_label == "Fail: API error"
    assert len(result.api_calls) >= 1
    assert result.api_calls[0].status == 500


def test_tauri_adapter_pass(tmp_path):
    page = _FakePage(text="Saved")
    adapter = TauriAdapter(page_factory=lambda _url: page)
    result = adapter.run_case(_case(app="tauri"), "ERP_Test", tmp_path)
    assert result.status == "PASS"
