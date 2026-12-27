"""Tauri WebView2 adapter using Playwright connect_over_cdp, API capture, and test-DB guard."""

from __future__ import annotations

import time
from collections.abc import Callable
from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..cases import (
    ApiCallRecord,
    CaseResult,
    ControlInfo,
    LogEntry,
    TestCase,
    find_unsupported_check_type,
    read_redacted_logs,
    redact_text,
    require_test_database,
)
from .playwright_web import (
    _confirmed_click,
    _read_op_state,
    _wait_for_loaded_list,
    _wait_for_operation_complete,
)
from .wpf import DEFAULT_CUSTOMER_CONTROLS, _write_placeholder_png


def _normalize_selector(target: str) -> str:
    """Convert bare control ids into CSS selectors matching data-testid, id, or name."""
    cleaned = target.strip()
    if cleaned.startswith(("[", "#", ".", "/", "css=", "xpath=", "text=")):
        return cleaned
    return f'[data-testid="{cleaned}"], #{cleaned}, [name="{cleaned}"]'


class TauriAdapter:
    """Connects Playwright to a Tauri test build started with remote debugging enabled."""

    def __init__(
        self,
        cdp_url: str = "http://127.0.0.1:9222",
        simulated_mode: str | None = None,
        page_factory: Callable[[str], Any] | None = None,
    ) -> None:
        self.cdp_url = cdp_url
        self.simulated_mode = simulated_mode
        self.page_factory = page_factory

    def inspect(self, cdp_url: str | None = None, timeout: int = 15) -> list[ControlInfo]:
        """Inspect interactive elements on the active Tauri WebView without clicking."""
        if self.simulated_mode:
            return list(DEFAULT_CUSTOMER_CONTROLS)

        url = cdp_url or self.cdp_url
        try:
            with self._open_page(url) as page:
                raw_controls = page.evaluate(
                    """() => {
                        const els = document.querySelectorAll('input, button, select, textarea, [data-testid]');
                        return Array.from(els).map((el, i) => ({
                            id: el.getAttribute('data-testid')
                                ? `[data-testid="${el.getAttribute('data-testid')}"]`
                                : (el.id ? `#${el.id}` : (el.name ? `[name="${el.name}"]` : `control-${i}`)),
                            name: el.getAttribute('aria-label') || el.textContent?.trim() || el.placeholder || el.id || `control-${i}`,
                            type: el.tagName.toLowerCase() === 'button' ? 'Button' : 'Text box',
                            enabled: !el.disabled
                        }));
                    }"""
                )
                return [ControlInfo.model_validate(item) for item in raw_controls]
        except Exception as exc:
            raise RuntimeError(f"Tauri CDP inspect failed at {url}: {exc}") from exc

    def run_case(
        self,
        case: TestCase,
        test_db: str,
        output_dir: Path,
        *,
        cdp_url: str | None = None,
        log_paths: list[str] | None = None,
        timeout: int = 30,
    ) -> CaseResult:
        """Execute one approved Tauri test case and record failed API calls and logs."""
        require_test_database(test_db)
        unsupported = find_unsupported_check_type(case)
        if unsupported:
            return CaseResult(
                case_id=case.id,
                title=case.title,
                requirement=case.requirement,
                status="BLOCKED",
                status_label="Blocked",
                summary=f"Unsupported check type: {unsupported}",
                expected=case.expected,
                observed=f"Check type '{unsupported}' is not supported.",
            )
        output_dir.mkdir(parents=True, exist_ok=True)
        screenshot_path = output_dir / f"{case.id}.png"
        extra_logs = read_redacted_logs(log_paths)

        if self.simulated_mode in ("clean", "buggy"):
            _write_placeholder_png(screenshot_path)
            now = datetime.now(UTC).strftime("%H:%M:%S")
            return CaseResult(
                case_id=case.id,
                title=case.title,
                requirement=case.requirement,
                status="PASS",
                status_label="Pass",
                summary="Tauri simulated checks matched the expected result.",
                expected=case.expected,
                observed=case.expected,
                screenshot=screenshot_path.name,
                screenshot_caption=f"Screenshot: {case.title}",
                logs=[LogEntry(timestamp=now, level="INFO", message="Simulated Tauri WebView2 run"), *extra_logs],
            )

        url = cdp_url or self.cdp_url
        api_calls: list[ApiCallRecord] = []
        steps_log: list[dict] = []
        now = datetime.now(UTC).strftime("%H:%M:%S")

        try:
            with self._open_page(url) as page:
                if hasattr(page, "on"):
                    def on_response(resp: Any) -> None:
                        if getattr(resp, "status", 200) >= 400:
                            body = ""
                            try:
                                body = redact_text(str(resp.text())[:300])
                            except Exception:  # noqa: BLE001
                                body = ""
                            api_calls.append(
                                ApiCallRecord(
                                    timestamp=datetime.now(UTC).strftime("%H:%M:%S"),
                                    method=getattr(resp.request, "method", "GET"),
                                    url=str(getattr(resp, "url", "")),
                                    status=int(resp.status),
                                    response=body or f"{resp.status} Error",
                                )
                            )

                    def on_failed(req: Any) -> None:
                        api_calls.append(
                            ApiCallRecord(
                                timestamp=datetime.now(UTC).strftime("%H:%M:%S"),
                                method=str(getattr(req, "method", "GET")),
                                url=str(getattr(req, "url", "")),
                                status=0,
                                response="Network request failed",
                            )
                        )

                    page.on("response", on_response)
                    page.on("requestfailed", on_failed)

                timeout_ms = timeout * 1000

                def read_state() -> tuple[str | None, int | None]:
                    return _read_op_state(page)

                needs_absence = any(c.type == "record_not_in_list" for c in case.checks)
                for step in case.steps:
                    sel = _normalize_selector(step.target)
                    if step.action == "restart":
                        page.reload(timeout=timeout_ms)
                    elif step.action == "click":
                        with _confirmed_click(read_state, needs_absence):
                            page.locator(sel).first.click(timeout=timeout_ms)
                    elif step.action == "clear":
                        page.locator(sel).first.fill("", timeout=timeout_ms)
                    elif step.action == "fill":
                        page.locator(sel).first.fill(step.value, timeout=timeout_ms)
                    elif step.action == "select":
                        page.locator(sel).first.select_option(step.value, timeout=timeout_ms)
                    steps_log.append(
                        {"action": step.action, "target": step.target, "status": "ok", "timestamp": now}
                    )

                mismatches: list[str] = []
                observed_parts: list[str] = []
                for check in case.checks:
                    sel = _normalize_selector(check.target)
                    if check.type == "visible_text":
                        target_text = check.equals.strip()
                        deadline = time.monotonic() + 5.0
                        actual = ""
                        while True:
                            actual = str(page.locator(sel).first.inner_text(timeout=timeout_ms)).strip()
                            if actual == target_text or time.monotonic() >= deadline:
                                break
                            time.sleep(0.1)
                        observed_parts.append(f"{check.target}={actual}")
                        if actual != target_text:
                            mismatches.append(f"Expected '{check.equals}', observed '{actual}'.")
                    elif check.type == "record_in_list":
                        deadline = time.monotonic() + 5.0
                        actual = ""
                        found = False
                        while True:
                            actual = str(page.locator(sel).first.inner_text(timeout=timeout_ms))
                            found = check.equals.lower() in actual.lower()
                            if found or time.monotonic() >= deadline:
                                break
                            time.sleep(0.1)
                        observed_parts.append(f"{check.target} contains '{check.equals}'={found}")
                        if not found:
                            mismatches.append(f"Expected '{check.equals}' in {check.target}, not found.")
                    elif check.type == "record_not_in_list":
                        _wait_for_operation_complete(read_state, None, require_transition=False)
                        actual = _wait_for_loaded_list(page, sel, timeout_ms=timeout_ms)
                        found = check.equals.lower() in actual.lower()
                        observed_parts.append(f"{check.target} contains '{check.equals}'={found}")
                        if found:
                            mismatches.append(f"Expected '{check.equals}' not to be in {check.target}, but it was found.")
                    elif check.type == "page_open":
                        title = str(page.title())
                        observed_parts.append(f"page={title}")
                        if check.equals.lower() not in title.lower():
                            mismatches.append(f"Expected page '{check.equals}', observed '{title}'.")
                    else:
                        raise ValueError(f"Unsupported check type: {check.type}")

                if hasattr(page, "screenshot"):
                    page.screenshot(path=str(screenshot_path))

                status = "PASS" if not mismatches else "FAIL"
                status_label = "Pass" if status == "PASS" else ("Fail: API error" if api_calls else "Fail: wrong result")
                return CaseResult(
                    case_id=case.id,
                    title=case.title,
                    requirement=case.requirement,
                    status=status,
                    status_label=status_label,
                    summary="All checks matched." if status == "PASS" else " ".join(mismatches),
                    expected=case.expected,
                    observed="; ".join(observed_parts),
                    possible_cause="check API error or selector state." if mismatches else "",
                    screenshot=screenshot_path.name if screenshot_path.is_file() else None,
                    screenshot_caption=f"Screenshot: {case.title}",
                    api_calls=api_calls,
                    logs=extra_logs,
                    steps_log=steps_log,
                )
        except Exception as exc:  # noqa: BLE001
            return CaseResult(
                case_id=case.id,
                title=case.title,
                requirement=case.requirement,
                status="BLOCKED",
                status_label="Blocked",
                summary=f"Tauri CDP execution blocked: {exc}",
                expected=case.expected,
                observed=str(exc),
                api_calls=api_calls,
                logs=extra_logs,
                steps_log=steps_log,
            )

    def _open_page(self, url: str):
        if self.page_factory is not None:
            return nullcontext(self.page_factory(url))
        from playwright.sync_api import sync_playwright

        class _CdpSession:
            def __enter__(self_inner):
                self_inner.pw = sync_playwright().start()
                self_inner.browser = self_inner.pw.chromium.connect_over_cdp(url)
                context = self_inner.browser.contexts[0] if self_inner.browser.contexts else self_inner.browser.new_context()
                return context.pages[0] if context.pages else context.new_page()

            def __exit__(self_inner, exc_type, exc, tb):
                self_inner.browser.close()
                self_inner.pw.stop()

        return _CdpSession()
