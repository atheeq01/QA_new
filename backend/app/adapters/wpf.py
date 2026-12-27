"""WPF FlaUI runner adapter with subprocess timeout, test-DB guard, and demo simulation."""

from __future__ import annotations

import json
import os
import struct
import subprocess
import zlib
from datetime import UTC, datetime
from pathlib import Path

from ..cases import (
    ApiCallRecord,
    CaseResult,
    ControlInfo,
    LogEntry,
    TestCase,
    find_unsupported_check_type,
    read_redacted_logs,
    require_test_database,
)

DEFAULT_CUSTOMER_CONTROLS = [
    ControlInfo(id="NameTextBox", name="Name", type="Text box", enabled=True),
    ControlInfo(id="PhoneTextBox", name="Phone", type="Text box", enabled=True),
    ControlInfo(id="SaveButton", name="Save", type="Button", enabled=True),
    ControlInfo(id="CancelButton", name="Cancel", type="Button", enabled=True),
]


def _write_placeholder_png(path: Path, rgb: tuple[int, int, int] = (242, 237, 230)) -> None:
    """Write a valid minimal PNG image using only stdlib so offline reports always work."""
    width, height = 320, 96
    row = b"\x00" + bytes(rgb) * width
    raw = row * height

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(png)


class WpfAdapter:
    """Calls the FlaUI UIA3 runner executable, or runs in deterministic demo mode."""

    def __init__(
        self,
        runner_cmd: list[str] | None = None,
        simulated_mode: str | None = None,
        app_target: str = "",
    ) -> None:
        runner = os.getenv("QA_WPF_RUNNER")
        self.runner_cmd = runner_cmd or ([runner] if runner else None)
        self.simulated_mode = simulated_mode
        self.app_target = app_target

    def inspect(self, app_target: str | None = None, timeout: int = 15) -> list[ControlInfo]:
        """Read controls without clicking. Returns ControlInfo list."""
        if self.simulated_mode:
            return list(DEFAULT_CUSTOMER_CONTROLS)
        app_target = app_target or self.app_target or os.getenv("QA_WPF_APP", "")
        if not self.runner_cmd or not app_target:
            raise ValueError("Set QA_WPF_RUNNER to the built runner and give the ERP .exe path as the target.")

        cmd = [*self.runner_cmd, "--inspect", "--app", app_target, "--timeout", str(timeout * 1000)]
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=timeout + 5,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise RuntimeError(f"WPF inspect failed: {exc}") from exc

        if proc.returncode != 0:
            raise RuntimeError(f"WPF inspect exited with code {proc.returncode}: {proc.stderr.strip()}")
        data = json.loads(proc.stdout)
        return [ControlInfo.model_validate(item) for item in data]

    def run_case(
        self,
        case: TestCase,
        test_db: str,
        output_dir: Path,
        *,
        app_target: str | None = None,
        log_paths: list[str] | None = None,
        timeout: int = 30,
    ) -> CaseResult:
        """Execute one approved WPF test case against a verified test database."""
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
            return self._simulate(case, screenshot_path, extra_logs)

        if not self.runner_cmd:
            return CaseResult(
                case_id=case.id,
                title=case.title,
                requirement=case.requirement,
                status="BLOCKED",
                status_label="Blocked",
                summary="WPF FlaUI runner is not configured on this host. Build runners/wpf on Windows or use demo simulation.",
                expected=case.expected,
                observed="No runner executable configured.",
                logs=extra_logs,
            )

        case_file = output_dir / f"{case.id}.case.json"
        out_file = output_dir / f"{case.id}.result.json"
        case_file.write_text(case.model_dump_json(indent=2), encoding="utf-8")
        cmd = [
            *self.runner_cmd,
            "--run",
            "--case",
            str(case_file),
            "--out",
            str(out_file),
            "--screenshot",
            str(screenshot_path),
            "--timeout",
            str(timeout * 1000),
        ]
        target_app = app_target or self.app_target or os.getenv("QA_WPF_APP", "")
        if target_app:
            cmd.extend(["--app", target_app])
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + 5, check=False)
        except subprocess.TimeoutExpired:
            return CaseResult(
                case_id=case.id,
                title=case.title,
                requirement=case.requirement,
                status="BLOCKED",
                status_label="Blocked",
                summary=f"WPF runner timed out after {timeout}s.",
                expected=case.expected,
                observed="Process timed out.",
                logs=extra_logs,
            )
        except OSError as exc:
            return CaseResult(
                case_id=case.id,
                title=case.title,
                requirement=case.requirement,
                status="BLOCKED",
                status_label="Blocked",
                summary=f"Could not launch WPF runner: {exc}",
                expected=case.expected,
                observed="Runner launch failed.",
                logs=extra_logs,
            )

        if not out_file.is_file():
            return CaseResult(
                case_id=case.id,
                title=case.title,
                requirement=case.requirement,
                status="BLOCKED",
                status_label="Blocked",
                summary=f"WPF runner exited ({proc.returncode}) without writing result JSON.",
                expected=case.expected,
                observed=proc.stderr.strip() or "No result file produced.",
                logs=extra_logs,
            )

        try:
            payload = json.loads(out_file.read_text(encoding="utf-8"))
            status = payload.get("status", "BLOCKED")
            if status not in ("PASS", "FAIL", "BLOCKED", "NEEDS_ANSWER"):
                status = "BLOCKED"
        except (OSError, ValueError):
            return CaseResult(
                case_id=case.id,
                title=case.title,
                requirement=case.requirement,
                status="BLOCKED",
                status_label="Blocked",
                summary="WPF runner produced invalid JSON output.",
                expected=case.expected,
                observed="Unreadable result file.",
                logs=extra_logs,
            )

        label = {"PASS": "Pass", "FAIL": "Fail: wrong result", "BLOCKED": "Blocked", "NEEDS_ANSWER": "Needs answer"}[status]
        return CaseResult(
            case_id=case.id,
            title=case.title,
            requirement=case.requirement,
            status=status,
            status_label=label,
            summary=payload.get("summary", ""),
            expected=case.expected,
            observed=payload.get("observed", ""),
            screenshot=screenshot_path.name if screenshot_path.is_file() else None,
            screenshot_caption=f"Screenshot: {case.title}",
            logs=extra_logs,
            steps_log=payload.get("stepsLog", []),
        )

    def _simulate(self, case: TestCase, screenshot_path: Path, extra_logs: list[LogEntry]) -> CaseResult:
        now = datetime.now(UTC).strftime("%H:%M:%S")
        _write_placeholder_png(screenshot_path)
        lower_title = case.title.lower()

        if self.simulated_mode == "buggy" and (case.type == "Duplicate" or "reuse" in lower_title or "duplicate" in lower_title):
            return CaseResult(
                case_id=case.id,
                title="A duplicate customer was saved",
                requirement=case.requirement,
                status="FAIL",
                status_label="Fail: wrong result",
                summary="The app saved a second customer with the same phone number.",
                expected="an error, and nothing saved.",
                observed="the screen showed Saved.",
                possible_cause="the server does not check for a repeated phone number.",
                screenshot=screenshot_path.name,
                screenshot_caption="Screenshot: Saved message",
                api_calls=[
                    ApiCallRecord(
                        timestamp=now,
                        method="POST",
                        url="/api/customers",
                        status=201,
                        expected_status=409,
                        response="201 Created (expected 409 Conflict)",
                    )
                ],
                logs=[
                    LogEntry(timestamp="10:42:07", level="INFO", message="Save clicked"),
                    LogEntry(timestamp="10:42:08", level="INFO", message="Customer 1043 created"),
                    *extra_logs,
                ],
            )

        if self.simulated_mode == "buggy" and ("next page" in lower_title or "page 2" in lower_title or case.id.upper() == "TC-07"):
            return CaseResult(
                case_id=case.id,
                title="The next page did not load",
                requirement=case.requirement,
                status="FAIL",
                status_label="Fail: API error",
                summary="The server failed when the app asked for page 2.",
                expected="page 2 of the customer list.",
                observed="an empty list.",
                possible_cause="the database query for page 2 has a fault.",
                screenshot=screenshot_path.name,
                screenshot_caption="Screenshot: empty list",
                api_calls=[
                    ApiCallRecord(
                        timestamp=now,
                        method="GET",
                        url="/api/customers?page=2",
                        status=500,
                        expected_status=200,
                        response="500 Internal Server Error",
                    )
                ],
                logs=[
                    LogEntry(timestamp="10:43:15", level="INFO", message="Next clicked"),
                    LogEntry(timestamp="10:43:16", level="ERROR", message="Customer query failed"),
                    *extra_logs,
                ],
            )

        return CaseResult(
            case_id=case.id,
            title=case.title,
            requirement=case.requirement,
            status="PASS",
            status_label="Pass",
            summary="All checks matched the expected result.",
            expected=case.expected,
            observed=case.expected,
            screenshot=screenshot_path.name,
            screenshot_caption=f"Screenshot: {case.title}",
            logs=[
                LogEntry(timestamp=now, level="INFO", message=f"Executed {len(case.steps)} step(s)"),
                LogEntry(timestamp=now, level="INFO", message=f"Verified {len(case.checks)} check(s)"),
                *extra_logs,
            ],
        )
