"""Selenium WebDriver adapter for inspecting screens and running approved multi-step web test cases."""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..cases import (
    CaseResult,
    ControlInfo,
    LogEntry,
    TestCase,
    read_redacted_logs,
    redact_text,
    require_test_database,
)
from .wpf import DEFAULT_CUSTOMER_CONTROLS, _write_placeholder_png


class SeleniumWebAdapter:
    """Controls a real web page via Selenium Chrome WebDriver without using screen coordinates."""

    def __init__(
        self,
        target_url: str = "",
        *,
        headless: bool = True,
        simulated_mode: str | None = None,
        driver_factory: Callable[[], Any] | None = None,
    ) -> None:
        self.target_url = target_url
        self.headless = headless
        self.simulated_mode = simulated_mode
        self.driver_factory = driver_factory

    def _create_driver(self) -> Any:
        if self.driver_factory is not None:
            return self.driver_factory()
        from selenium import webdriver
        from selenium.webdriver.chrome.options import Options

        options = Options()
        if self.headless:
            options.add_argument("--headless=new")
        options.add_argument("--no-sandbox")
        options.add_argument("--disable-dev-shm-usage")
        options.add_argument("--window-size=1280,900")
        options.set_capability("goog:loggingPrefs", {"browser": "ALL"})
        return webdriver.Chrome(options=options)

    def _find_element(self, driver: Any, target: str, timeout: int = 10) -> Any:
        from selenium.webdriver.common.by import By
        from selenium.webdriver.support import expected_conditions as EC
        from selenium.webdriver.support.ui import WebDriverWait

        wait = WebDriverWait(driver, timeout)
        if target.startswith(("#", ".", "[", "/")):
            by = By.XPATH if target.startswith("/") else By.CSS_SELECTOR
            return wait.until(EC.presence_of_element_located((by, target)))
        # Support bare element ids as well as CSS tag selectors
        try:
            return wait.until(EC.presence_of_element_located((By.ID, target)))
        except Exception:  # noqa: BLE001
            return wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, target)))

    def inspect(self, target_url: str | None = None, timeout: int = 15) -> list[ControlInfo]:
        """Inspect interactive elements on a web page using Selenium without clicking."""
        if self.simulated_mode:
            return list(DEFAULT_CUSTOMER_CONTROLS)

        url = target_url or self.target_url
        if not url:
            raise ValueError("A target URL (http:// or https://) is required for Selenium inspect.")

        driver = None
        try:
            driver = self._create_driver()
            driver.set_page_load_timeout(timeout)
            driver.get(url)
            raw_controls = driver.execute_script(
                """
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
                """
            )
            return [ControlInfo.model_validate(item) for item in (raw_controls or [])]
        except Exception as exc:
            raise RuntimeError(f"Selenium inspect failed at {url}: {exc}") from exc
        finally:
            if driver is not None:
                try:
                    driver.quit()
                except Exception:  # noqa: BLE001
                    pass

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
        """Execute one approved web test case using Selenium WebDriver."""
        require_test_database(test_db)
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
                summary="Selenium simulated checks matched the expected result.",
                expected=case.expected,
                observed=case.expected,
                screenshot=screenshot_path.name,
                screenshot_caption=f"Screenshot: {case.title}",
                logs=[LogEntry(timestamp=now, level="INFO", message="Simulated Selenium web run"), *extra_logs],
            )

        url = target_url or self.target_url
        if not url:
            return CaseResult(
                case_id=case.id,
                title=case.title,
                requirement=case.requirement,
                status="BLOCKED",
                status_label="Blocked",
                summary="No target URL provided for Selenium web run.",
                expected=case.expected,
                observed="Missing target URL.",
                logs=extra_logs,
            )

        logs: list[LogEntry] = list(extra_logs)
        steps_log: list[dict] = []
        driver = None

        try:
            from selenium.webdriver.support.ui import Select

            driver = self._create_driver()
            driver.set_page_load_timeout(timeout)
            driver.get(url)

            for step in case.steps:
                ts = datetime.now(UTC).strftime("%H:%M:%S")
                if step.action == "restart":
                    driver.refresh()
                elif step.action == "click":
                    self._find_element(driver, step.target, timeout=min(timeout, 10)).click()
                elif step.action == "fill":
                    el = self._find_element(driver, step.target, timeout=min(timeout, 10))
                    el.clear()
                    el.send_keys(step.value)
                elif step.action == "select":
                    el = self._find_element(driver, step.target, timeout=min(timeout, 10))
                    sel = Select(el)
                    try:
                        sel.select_by_visible_text(step.value)
                    except Exception:  # noqa: BLE001
                        sel.select_by_value(step.value)
                steps_log.append(
                    {"action": step.action, "target": step.target, "status": "ok", "timestamp": ts}
                )

            driver.save_screenshot(str(screenshot_path))

            # Collect browser console errors if supported by the driver
            try:
                for entry in driver.get_log("browser"):
                    level = str(entry.get("level", "INFO")).upper()
                    if level in ("SEVERE", "ERROR", "WARNING"):
                        logs.append(
                            LogEntry(
                                timestamp=datetime.now(UTC).strftime("%H:%M:%S"),
                                level="ERROR" if level == "SEVERE" else level,
                                message=redact_text(str(entry.get("message", ""))[:300]),
                            )
                        )
            except Exception:  # noqa: BLE001
                pass

            mismatches: list[str] = []
            observed_parts: list[str] = []
            for check in case.checks:
                if check.type == "visible_text":
                    deadline = time.time() + 5
                    actual = ""
                    while time.time() < deadline:
                        el = self._find_element(driver, check.target, timeout=5)
                        actual = (el.text or el.get_attribute("value") or "").strip() if el.is_displayed() else ""
                        if check.equals.strip() in actual:
                            break
                        time.sleep(0.2)
                    observed_parts.append(f"{check.target}={actual}")
                    if check.equals.strip() not in actual:
                        mismatches.append(f"Expected '{check.equals}', observed '{actual}'.")
                elif check.type == "record_in_list":
                    deadline = time.time() + 5
                    actual = ""
                    found = False
                    while time.time() < deadline:
                        el = self._find_element(driver, check.target, timeout=5)
                        actual = el.text or ""
                        found = check.equals.lower() in actual.lower()
                        if found:
                            break
                        time.sleep(0.2)
                    observed_parts.append(f"{check.target} contains '{check.equals}'={found}")
                    if not found:
                        mismatches.append(f"Expected '{check.equals}' in {check.target}, not found.")
                elif check.type == "page_open":
                    title = str(driver.title or "")
                    observed_parts.append(f"page={title}")
                    if check.equals.lower() not in title.lower():
                        mismatches.append(f"Expected page '{check.equals}', observed '{title}'.")

            status = "PASS" if not mismatches else "FAIL"
            status_label = "Pass" if status == "PASS" else "Fail: wrong result"
            return CaseResult(
                case_id=case.id,
                title=case.title,
                requirement=case.requirement,
                status=status,
                status_label=status_label,
                summary="All checks matched." if status == "PASS" else " ".join(mismatches),
                expected=case.expected,
                observed="; ".join(observed_parts),
                possible_cause="check selector state or app validation." if mismatches else "",
                screenshot=screenshot_path.name if screenshot_path.is_file() else None,
                screenshot_caption=f"Screenshot: {case.title}",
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
                summary=f"Selenium execution blocked: {exc}",
                expected=case.expected,
                observed=str(exc),
                logs=logs,
                steps_log=steps_log,
            )
        finally:
            if driver is not None:
                try:
                    driver.quit()
                except Exception:  # noqa: BLE001
                    pass
