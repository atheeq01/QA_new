"""Playwright web adapter for inspecting screens and running approved multi-step test cases."""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from contextlib import contextmanager, nullcontext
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
from .wpf import DEFAULT_CUSTOMER_CONTROLS, _write_placeholder_png


def _short_url(url: str) -> str:
    """Strip query strings which may contain tokens or personal data."""
    return str(url).split("?", 1)[0]


def _wait_for_text(page: Any, selector: str, expected: str, seconds: float = 5.0) -> str:
    """Poll until the element shows the expected text, so slow saves are not reported as failures."""
    deadline = time.monotonic() + seconds
    while True:
        loc = page.locator(selector).first
        visible = loc.is_visible() if hasattr(loc, "is_visible") else True
        actual = str(loc.inner_text(timeout=int(seconds * 1000))).strip() if visible else ""
        if expected.lower() in actual.lower() or time.monotonic() >= deadline:
            return actual
        time.sleep(0.1)


def _wait_for_exact_text(page: Any, selector: str, expected: str, seconds: float = 5.0) -> str:
    """Poll until the element's trimmed text matches expected (case-sensitive exact match)."""
    target = expected.strip()
    deadline = time.monotonic() + seconds
    while True:
        loc = page.locator(selector).first
        visible = loc.is_visible() if hasattr(loc, "is_visible") else True
        actual = str(loc.inner_text(timeout=int(seconds * 1000))).strip() if visible else ""
        if actual == target or time.monotonic() >= deadline:
            return actual
        time.sleep(0.1)


def _read_op_state(page: Any) -> tuple[str | None, int | None]:
    """Sample both markers together so they describe the same operation."""
    state, raw = page.evaluate(
        "() => [document.body?.dataset.opState, document.body?.dataset.opSeq]"
    )
    return state, int(raw) if raw and raw.isdecimal() else None


def _wait_for_operation_complete(
    read_state: Callable[[], tuple[str | None, int | None]],
    op_seq_before: int | None,
    seconds: float = 5.0,
    *,
    require_transition: bool = True,
) -> None:
    """An idle page alone does not prove that a click has finished."""
    deadline = time.monotonic() + seconds
    saw_busy = False
    while time.monotonic() < deadline:
        state, seq = read_state()
        if state == "busy":
            saw_busy = True
        if state == "idle":
            advanced = seq is not None and op_seq_before is not None and seq > op_seq_before
            if not require_transition or advanced or (op_seq_before is None and saw_busy):
                return
        time.sleep(0.1)
    raise RuntimeError("Operation completion could not be confirmed before refreshing the list.")


@contextmanager
def _confirmed_click(read_state: Callable[[], tuple[str | None, int | None]], required: bool):
    """Do not let a later click or reload replace proof of an earlier write."""
    if not required:
        yield
        return
    state, baseline = read_state()
    if state != "idle":
        raise RuntimeError("Cannot confirm an idle application before clicking.")
    yield
    _wait_for_operation_complete(read_state, baseline)


# An empty, loaded list may have zero height. Read readiness and rows in
# one DOM snapshot so a rerender cannot invalidate the loading signal.
_LIST_SNAPSHOT = """e => {
    const visible = e.checkVisibility({visibilityProperty: true, opacityProperty: true})
        && !e.closest('[hidden], [aria-hidden="true"]');
    const empty = !e.children.length && !e.textContent.trim();
    if (!visible || e.dataset.loaded !== "true") return null;
    if (empty) return "";
    return e.getBoundingClientRect().height > 0 && e.innerText.trim() ? e.innerText : null;
}"""


def _wait_for_loaded_list(page: Any, selector: str, seconds: float = 5.0, timeout_ms: int = 30000) -> str:
    """Reload page and wait for positive confirmation that the list finished loading."""
    page.reload(timeout=timeout_ms)
    deadline = time.monotonic() + seconds
    loc = page.locator(selector)
    while time.monotonic() < deadline:
        if loc.count() == 1:
            text = loc.evaluate(_LIST_SNAPSHOT, timeout=int(seconds * 1000))
            if text is not None:
                return text
        time.sleep(0.1)
    raise RuntimeError(f"List control {selector} missing, ambiguous or not confirmed loaded.")


class PlaywrightWebAdapter:
    """Controls a real web page via Playwright Chromium without using screen coordinates."""

    def __init__(
        self,
        target_url: str = "",
        *,
        headless: bool = True,
        simulated_mode: str | None = None,
        page_factory: Callable[[str], Any] | None = None,
    ) -> None:
        self.target_url = target_url
        self.headless = headless
        self.simulated_mode = simulated_mode
        self.page_factory = page_factory

    def inspect(self, target_url: str | None = None, timeout: int = 15) -> list[ControlInfo]:
        """Inspect interactive elements on a web page without clicking."""
        if self.simulated_mode:
            return list(DEFAULT_CUSTOMER_CONTROLS)

        url = target_url or self.target_url
        if not url:
            raise ValueError("A target URL (http:// or https://) is required for Playwright inspect.")
        try:
            with self._open_page(url, timeout=timeout) as page:
                raw_controls = page.evaluate(
                    """() => {
                        const els = document.querySelectorAll(
                            'input, button, select, textarea, a[href], [data-testid], [role="button"]'
                        );
                        return Array.from(els).map((el, i) => {
                            const id = el.getAttribute('data-testid')
                                ? `[data-testid="${el.getAttribute('data-testid')}"]`
                                : (el.id ? `#${el.id}` : (el.name ? `[name="${el.name}"]` : `control-${i}`));
                            const label = (el.labels && el.labels[0] && el.labels[0].innerText)
                                || el.getAttribute('aria-label')
                                || (el.innerText || '').trim()
                                || el.placeholder
                                || el.id
                                || el.name
                                || `control-${i}`;
                            const tag = el.tagName.toLowerCase();
                            const type = tag === 'button' || el.getAttribute('role') === 'button'
                                ? 'Button'
                                : (tag === 'select' ? 'Select' : (tag === 'a' ? 'Link' : 'Text box'));
                            return { id, name: label.slice(0, 120), type, enabled: !el.disabled };
                        });
                    }"""
                )
                return [ControlInfo.model_validate(item) for item in raw_controls]
        except Exception as exc:
            raise RuntimeError(f"Playwright inspect failed at {url}: {exc}") from exc

    def run_case(
        self,
        case: TestCase,
        test_db: str,
        output_dir: Path,
        *,
        target_url: str | None = None,
        log_paths: list[str] | None = None,
        timeout: int = 30,
    ) -> CaseResult:
        """Execute one approved web test case and capture failed API calls, console errors, and screenshot."""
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
                summary="Playwright simulated checks matched the expected result.",
                expected=case.expected,
                observed=case.expected,
                screenshot=screenshot_path.name,
                screenshot_caption=f"Screenshot: {case.title}",
                logs=[LogEntry(timestamp=now, level="INFO", message="Simulated Playwright web run"), *extra_logs],
            )

        url = target_url or self.target_url
        if not url:
            return CaseResult(
                case_id=case.id,
                title=case.title,
                requirement=case.requirement,
                status="BLOCKED",
                status_label="Blocked",
                summary="No target URL provided for Playwright web run.",
                expected=case.expected,
                observed="Missing target URL.",
                logs=extra_logs,
            )

        api_calls: list[ApiCallRecord] = []
        logs: list[LogEntry] = list(extra_logs)
        steps_log: list[dict] = []
        timeout_ms = timeout * 1000

        try:
            with self._open_page(url, timeout=timeout) as page:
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
                                    url=_short_url(getattr(resp, "url", "")),
                                    status=int(resp.status),
                                    response=body or f"{resp.status} Error",
                                )
                            )

                    def on_failed(req: Any) -> None:
                        api_calls.append(
                            ApiCallRecord(
                                timestamp=datetime.now(UTC).strftime("%H:%M:%S"),
                                method=str(getattr(req, "method", "GET")),
                                url=_short_url(getattr(req, "url", "")),
                                status=0,
                                response="Network request failed",
                            )
                        )

                    def on_pageerror(err: Any) -> None:
                        logs.append(
                            LogEntry(
                                timestamp=datetime.now(UTC).strftime("%H:%M:%S"),
                                level="ERROR",
                                message=f"PAGE ERROR: {redact_text(str(err)[:300])}",
                            )
                        )

                    def on_console(msg: Any) -> None:
                        if getattr(msg, "type", "") == "error":
                            logs.append(
                                LogEntry(
                                    timestamp=datetime.now(UTC).strftime("%H:%M:%S"),
                                    level="ERROR",
                                    message=f"CONSOLE: {redact_text(str(getattr(msg, 'text', ''))[:300])}",
                                )
                            )

                    page.on("response", on_response)
                    page.on("requestfailed", on_failed)
                    page.on("pageerror", on_pageerror)
                    page.on("console", on_console)

                def read_state() -> tuple[str | None, int | None]:
                    return _read_op_state(page)

                needs_absence = any(c.type == "record_not_in_list" for c in case.checks)
                for step in case.steps:
                    ts = datetime.now(UTC).strftime("%H:%M:%S")
                    if step.action == "restart":
                        page.reload(timeout=timeout_ms)
                    elif step.action == "click":
                        with _confirmed_click(read_state, needs_absence):
                            page.locator(step.target).first.click(timeout=timeout_ms)
                    elif step.action == "fill":
                        page.locator(step.target).first.fill(step.value, timeout=timeout_ms)
                    elif step.action == "clear":
                        page.locator(step.target).first.fill("", timeout=timeout_ms)
                    elif step.action == "select":
                        page.locator(step.target).first.select_option(step.value, timeout=timeout_ms)
                    steps_log.append(
                        {"action": step.action, "target": step.target, "status": "ok", "timestamp": ts}
                    )

                mismatches: list[str] = []
                observed_parts: list[str] = []
                for check in case.checks:
                    if check.type == "visible_text":
                        actual = _wait_for_exact_text(page, check.target, check.equals)
                        observed_parts.append(f"{check.target}={actual}")
                        if actual.strip() != check.equals.strip():
                            mismatches.append(f"Expected '{check.equals}', observed '{actual}'.")
                    elif check.type == "record_in_list":
                        actual = _wait_for_text(page, check.target, check.equals)
                        found = check.equals.lower() in actual.lower()
                        observed_parts.append(f"{check.target} contains '{check.equals}'={found}")
                        if not found:
                            mismatches.append(f"Expected '{check.equals}' in {check.target}, not found.")
                    elif check.type == "record_not_in_list":
                        _wait_for_operation_complete(read_state, None, require_transition=False)
                        actual = _wait_for_loaded_list(page, check.target, seconds=5.0, timeout_ms=timeout_ms)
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
                    page.screenshot(path=str(screenshot_path), full_page=True)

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
                    possible_cause="check failed API call or page state." if mismatches else "",
                    screenshot=screenshot_path.name if screenshot_path.is_file() else None,
                    screenshot_caption=f"Screenshot: {case.title}",
                    api_calls=api_calls,
                    logs=logs,
                    steps_log=steps_log,
                )
        except Exception as exc:  # noqa: BLE001
            return CaseResult(
                case_id=case.id,
                title=case.title,
                requirement=case.requirement,
                status="BLOCKED",
                status_label="Blocked",
                summary=f"Playwright execution blocked: {exc}",
                expected=case.expected,
                observed=str(exc),
                api_calls=api_calls,
                logs=logs,
                steps_log=steps_log,
            )

    def _open_page(self, url: str, *, timeout: int = 15):
        if self.page_factory is not None:
            return nullcontext(self.page_factory(url))
        from playwright.sync_api import sync_playwright

        headless = self.headless
        channel = os.getenv("BROWSER_CHANNEL") or None

        class _PlaywrightSession:
            def __enter__(self_inner):
                self_inner.pw = sync_playwright().start()
                kwargs: dict[str, Any] = {"headless": headless}
                if channel:
                    kwargs["channel"] = channel
                self_inner.browser = self_inner.pw.chromium.launch(**kwargs)
                self_inner.page = self_inner.browser.new_page()
                self_inner.page.set_default_timeout(timeout * 1000)
                self_inner.page.goto(url)
                return self_inner.page

            def __exit__(self_inner, exc_type, exc, tb):
                self_inner.browser.close()
                self_inner.pw.stop()

        return _PlaywrightSession()
