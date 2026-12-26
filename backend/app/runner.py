"""Generate approved Playwright tests and produce a model-free evidence report."""

import hashlib
import html
import json
import os
import platform
import pprint
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import TypeAdapter

from frontend.render import component, render_page

from . import _ipc
from .schemas.intake import BuildId, CommandName, IPCContract

SCRIPT = "test_generated.py"
TAURI_HEADER = "# QA runtime: tauri-mock\n"
CASE_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,79}")
HOST = re.compile(r"[a-zA-Z0-9.:-]+")
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _write_json(path: Path, value) -> None:
    path.write_text(
        json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )


def _read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _validate_cases(suite: list[dict]) -> None:
    if not isinstance(suite, list) or not suite:
        raise ValueError("The approved suite must contain at least one case.")
    ids = set()
    for case in suite:
        case_id = case.get("id") if isinstance(case, dict) else None
        if not isinstance(case_id, str) or not CASE_ID.fullmatch(case_id):
            raise ValueError(
                "Case IDs must use letters, digits, hyphens, or underscores."
            )
        if case_id.casefold() in ids:
            raise ValueError("Case IDs must be unique.")
        ids.add(case_id.casefold())
        for key, field_type in (
            ("build_id", BuildId),
            ("expected_command", CommandName),
        ):
            if key in case:
                TypeAdapter(field_type).validate_python(case[key], strict=True)

        if "ipc_contract" in case:
            IPCContract.model_validate(case["ipc_contract"])
            if not case.get("expected_command"):
                raise ValueError("IPC contracts require an expected command")
        for name in (
            "requirement",
            "priority",
            "expected",
            "result_role",
            "skip_reason",
            "blocked_reason",
        ):
            if name in case and not isinstance(case[name], str):
                raise ValueError(f"{case_id}: {name} must be text.")
        if not case.get("expected") or not isinstance(case.get("steps"), list):
            raise ValueError(
                f"{case_id}: expected result and structured steps are required."
            )
        for step in case["steps"]:
            if (
                not isinstance(step, dict)
                or step.get("action") not in ("fill", "select", "click")
                or not isinstance(step.get("label"), str)
                or not step["label"]
                or (
                    step["action"] != "click" and not isinstance(step.get("value"), str)
                )
            ):
                raise ValueError(f"{case_id}: unsupported action or incomplete step.")


def _case_header(suite):
    content = json.dumps(suite, sort_keys=True, allow_nan=False).encode()
    return f"# Reviewed cases SHA256: {_sha256(content)}\n"


def _render_suite(suite: list[dict], runtime="web") -> str:
    template = (
        Path(__file__).with_name("_runner_template.py").read_text(encoding="utf-8")
    )
    if runtime not in ("web", "tauri-mock"):
        raise ValueError("Unknown replay runtime")
    if runtime == "web" and any(
        c.get("build_id") or c.get("expected_command") for c in suite
    ):
        raise ValueError("IPC expectations require tauri-mock")
    hooks = {
        "# IPC_HELPERS": Path(_ipc.__file__).read_text(encoding="utf-8"),
        "    # IPC_START": (
            "    check_ipc(page, record, case=case)\n"
            "    marker = page.evaluate_handle('() => window.__QA_TAURI__')"
        ),
        "            # IPC_CLICK": (
            "            if case.get('expected_command'):\n"
            "                boundary = observe_click(page, label)"
        ),
        "            # IPC_AFTER_CLICK": (
            "            if case.get('expected_command'):\n"
            "                record['ipc_before_click'] = boundary.evaluate('b => b.count')"
        ),
        "    # IPC_END": "    check_ipc(page, record, final=True, marker=marker, case=case)",
        "        # IPC_BLOCKED": (
            "    except IPCBlocked:\n"
            "        pass  # check_ipc recorded the safe failure reason."
        ),
    }
    for marker, code in hooks.items():
        if template.count(marker + "\n") != 1:
            raise ValueError("Missing or duplicate IPC hook")
        template = template.replace(
            marker + "\n", code + "\n" if runtime == "tauri-mock" else ""
        )
    if runtime == "tauri-mock":
        template = TAURI_HEADER + _case_header(suite) + template
    return template.replace(
        "CASES = ()", "CASES = " + pprint.pformat(suite, sort_dicts=False), 1
    )


def _manifest(suite: list[dict], content: str, runtime="web") -> dict:
    return {
        **({"runtime": runtime} if runtime != "web" else {}),
        "script": SCRIPT,
        "script_sha256": _sha256(content.encode()),
        "tests": [
            {
                "id": case["id"],
                "requirement": case.get("requirement", ""),
                "nodeid": f"{SCRIPT}::test_approved_case[{case['id']}]",
            }
            for case in suite
        ],
    }


def generate(suite: list[dict], directory: Path, *, runtime="web") -> Path:
    """Write the standalone pytest script, canonical case data, and case-to-test manifest."""
    # A JSON snapshot prevents custom Python representations from entering the script.
    suite = json.loads(json.dumps(suite, ensure_ascii=False, allow_nan=False))
    _validate_cases(suite)
    directory.mkdir(parents=True, exist_ok=True)
    content = _render_suite(suite, runtime)
    script = directory / SCRIPT
    script.write_text(content, encoding="utf-8", newline="\n")
    _write_json(directory / "cases.json", suite)
    _write_json(directory / "manifest.json", _manifest(suite, content, runtime))
    return script


def _target_label(target: str) -> str:
    parsed = urlsplit(target)
    if (
        parsed.scheme not in ("http", "https")
        or not parsed.hostname
        or not HOST.fullmatch(parsed.hostname)
        or parsed.username is not None
        or parsed.port == 0
        or any(character.isspace() or character == "\\" for character in target)
    ):
        raise ValueError(
            "The approved browser target must be an HTTP(S) URL without user info."
        )
    # Avoid reporting secrets that might be in a query string or fragment.
    return f"{parsed.scheme}://{parsed.netloc}{parsed.path}"


def _launch_tests(
    target: str, attempt: Path, suite: list[dict], remaining: int
) -> None:
    env = {
        key: value
        for key, value in os.environ.items()
        if key.upper()
        in {
            "PATH",
            "HOME",
            "TEMP",
            "TMP",
            "TMPDIR",
            "USERPROFILE",
            "SYSTEMROOT",
            "WINDIR",
            "LOCALAPPDATA",
            "APPDATA",
            "LANG",
            "PLAYWRIGHT_BROWSERS_PATH",
            "COMSPEC",
            "PATHEXT",
            "LD_LIBRARY_PATH",
        }
    }
    env.update(
        PYTEST_DISABLE_PLUGIN_AUTOLOAD="1", QA_TARGET=target, QA_ATTEMPT=str(attempt)
    )
    config = attempt / "pytest.ini"
    config.write_text("[pytest]\n", encoding="utf-8")
    with (attempt / "pytest.log").open("wb") as log:
        try:
            subprocess.run(
                [
                    sys.executable,
                    "-I",
                    "-m",
                    "pytest",
                    "-c",
                    str(config),
                    "--noconftest",
                    "-p",
                    "no:cacheprovider",
                    "--color=no",
                    "--tb=no",
                    f"--junitxml={attempt / 'pytest.xml'}",
                    "-q",
                    f"approved/{SCRIPT}",
                ],
                cwd=attempt,
                env=env,
                stdout=log,
                stderr=subprocess.STDOUT,
                check=False,
                timeout=min(
                    remaining, 20 + sum(30 + 4 * len(case["steps"]) for case in suite)
                ),
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            log.write(
                f"\nPytest execution did not complete ({type(exc).__name__}).\n".encode()
            )


def _pytest_outcomes(attempt: Path) -> dict:
    try:
        tests = ET.parse(attempt / "pytest.xml").getroot().iter("testcase")
        outcomes = {}
        for test in tests:
            name = test.get("name")
            if name in outcomes:
                return {}
            if test.find("error") is not None:
                outcomes[name] = "blocked"
            elif test.find("skipped") is not None:
                outcomes[name] = "skipped"
            elif test.find("failure") is not None:
                outcomes[name] = "failed"
            else:
                outcomes[name] = "passed"
        return outcomes
    except (OSError, ET.ParseError):
        return {}


def _artifact(path: Path) -> bytes:
    if path.is_symlink():
        return b""
    try:
        return path.read_bytes()
    except OSError:
        return b""


def _result(
    case: dict, attempt: Path, pytest_status: str | None, runtime="web"
) -> dict:
    case_id = case["id"]
    log_path = Path("evidence", f"case-{case_id}.json")
    screenshot_path = log_path.with_suffix(".png")
    raw_log = _artifact(attempt / log_path)
    try:
        record = json.loads(raw_log)
    except (ValueError, UnicodeError):
        record = {}
    if (
        not isinstance(record, dict)
        or record.get("id") != case_id
        or not isinstance(record.get("details"), str)
    ):
        record = {}

    screenshot = _artifact(attempt / screenshot_path)
    valid_screenshot = (
        screenshot.startswith(PNG_SIGNATURE)
        and screenshot.endswith(b"IEND\xaeB\x60\x82")
        and record.get("screenshot_sha256") == _sha256(screenshot)
    )
    status, details = (
        "blocked",
        "Pytest did not provide a complete matching case result.",
    )
    assertion_passed = False
    if pytest_status == "passed" and record.get("status") == "passed":
        if record.get("assertion_passed") is True and valid_screenshot:
            status, details = "passed", record["details"]
            assertion_passed = True
        else:
            details = (
                "Assertion completion or screenshot evidence could not be verified."
            )
    elif pytest_status == "failed" and record.get("status") in ("failed", "blocked"):
        status, details = record["status"], record["details"]
    elif (
        pytest_status == "skipped"
        and record.get("status") == "skipped"
        and case.get("skip_reason")
    ):
        status, details = "skipped", case["skip_reason"]

    if runtime == "tauri-mock" and status in ("passed", "failed"):
        if not _ipc.verified_ipc(case, record):
            status, details = "blocked", "Mocked IPC evidence could not be verified."
            assertion_passed = False
        else:
            ipc = record["ipc"]
            commands = ", ".join(call["command"] for call in ipc["calls"])
            details += f" Tauri API {ipc['version']} mocked commands: {commands}."
            if case.get("ipc_contract"):
                details += " IPC argument and result shapes matched."

    if runtime == "tauri-mock":
        if case.get("build_id"):
            details += f" Reviewed build {case['build_id']}."
        if case.get("expected_command"):
            details += f" Expected after click: {case['expected_command']}."

    return {
        "id": case_id,
        "status": status,
        "details": details,
        "test_id": f"{SCRIPT}::test_approved_case[{case_id}]",
        "assertion_passed": assertion_passed,
        "assertion_mismatch": status == "failed",
        "finding": (
            "Possible application defect. Check the observed value against the requirement."
            if status == "failed" and record.get("actual") is not None
            else "Unresolved. Check the locator and page state."
            if status == "failed"
            else "Execution or evidence issue. Inspect the runner log."
            if status == "blocked"
            else ""
        ),
        "screenshot": screenshot_path.as_posix() if valid_screenshot else None,
        "log": log_path.as_posix() if record else "pytest.log",
        "observed": record.get("observed", []),
        "actual": record.get("actual"),
    }


def _verified_results(attempt: Path, suite: list[dict]) -> list[dict]:
    approved = attempt / "approved"
    manifest = _read_json(approved / "manifest.json")
    script = _artifact(approved / SCRIPT)
    runtime = "tauri-mock" if script.startswith(TAURI_HEADER.encode()) else "web"
    outcomes = _pytest_outcomes(attempt)
    if manifest.get("runtime", "web") != runtime or manifest.get(
        "script_sha256"
    ) != _sha256(script):
        outcomes = {}
    if script.startswith(
        (TAURI_HEADER + "# Reviewed cases SHA256:").encode()
    ) and not script.startswith((TAURI_HEADER + _case_header(suite)).encode()):
        outcomes = {}
    expected = {f"test_approved_case[{case['id']}]" for case in suite}
    if set(outcomes) != expected:
        outcomes = {}
    return [
        _result(
            case, attempt, outcomes.get(f"test_approved_case[{case['id']}]"), runtime
        )
        for case in suite
    ]


def verify_evidence(attempt: Path) -> list[dict]:
    """Recheck a completed attempt against its original case and pytest evidence."""
    suite = _read_json(attempt / "approved" / "cases.json")
    _validate_cases(suite)
    return _verified_results(attempt, suite)


def run(
    directory: Path, target: str, attempt: Path, *, metadata: dict | None = None
) -> list[dict]:
    """Replay one immutable suite in a new attempt and generate an offline report."""
    target_label = _target_label(target)
    suite = _read_json(directory / "cases.json")
    _validate_cases(suite)
    if (
        metadata
        and "approved_suite" in metadata
        and metadata["approved_suite"] != suite
    ):
        raise PermissionError("Generated cases no longer match the reviewed suite")
    script = (directory / SCRIPT).read_text(encoding="utf-8")
    stored = _read_json(directory / "manifest.json")
    runtime = stored.get("runtime", "web")
    metadata = {"runtime": runtime, **(metadata or {})}
    if metadata["runtime"] != runtime:
        raise PermissionError("Replay runtime differs from generated suite")
    manifest = _manifest(suite, script, runtime)
    if script != _render_suite(suite, runtime) or stored != manifest:
        raise ValueError(
            "The generated test script or manifest differs from its approved case data."
        )
    attempt = attempt.resolve()
    if attempt.exists() and any(attempt.iterdir()):
        raise FileExistsError("Choose an empty directory for each test attempt.")
    approved = attempt / "approved"
    approved.mkdir(parents=True, exist_ok=False)
    (approved / SCRIPT).write_text(script, encoding="utf-8", newline="\n")
    _write_json(approved / "cases.json", suite)
    _write_json(approved / "manifest.json", manifest)

    _launch_tests(
        target, attempt, suite, (metadata or {}).get("remaining_seconds", 1200)
    )
    results = _verified_results(attempt, suite)
    _write_json(attempt / "results.json", results)
    _report(attempt, suite, results, target_label, metadata or {})
    return results


def _report(
    attempt: Path, suite: list[dict], results: list[dict], target: str, metadata: dict
) -> None:
    def escape(value):
        return html.escape(str(value))

    def link(label, relative):
        if relative and (attempt / relative).is_file():
            return f'<a href="{escape(relative)}">{escape(label)}</a>'
        return ""

    counts = Counter(result["status"] for result in results)
    metrics = "".join(
        f'<div class="metric {status}"><strong>{counts[status]}</strong><span>{status.title()}</span></div>'
        for status in ("passed", "failed", "blocked", "skipped")
    )
    requirements = set(metadata.get("requirements", []))
    requirements.update(
        case["requirement"] for case in suite if case.get("requirement")
    )
    covered = {
        case["requirement"]
        for case, result in zip(suite, results, strict=True)
        if case.get("requirement") and result["status"] in ("passed", "failed")
    }
    gaps = sorted(requirements - covered)
    recommendations = (
        "Hold pending resolution or verification."
        if any(result["status"] != "passed" for result in results) or gaps
        else "Verified for the tested scope."
    )
    rows = []
    for case, result in zip(suite, results, strict=True):
        status = result["status"]
        evidence = " · ".join(
            filter(
                None,
                (
                    link("Log", result["log"]),
                    link("Screenshot", result["screenshot"]),
                ),
            )
        )
        observed = " / ".join(result["observed"])
        rows.append(
            component(
                "case",
                requirement=escape(case.get("requirement", "")),
                case_id=escape(case["id"]),
                priority=escape(case.get("priority", "")),
                test_id=escape(result["test_id"]),
                status=escape(status),
                title=escape(status.title()),
                details=escape(result["details"]),
                finding=escape(result["finding"]),
                expected=escape(case["expected"]),
                observed=escape("Observed " + observed) if observed else "",
                evidence=evidence,
            )
        )

    cargo = metadata.get("runtime") == "cargo"
    summary_links = " · ".join(
        filter(
            None,
            (
                link("Reviewed cases", "approved/cases.json"),
                link("Pytest script", f"approved/{SCRIPT}"),
                link("Manifest", "approved/manifest.json"),
                link("Runner log", "pytest.log"),
                link("Pytest results", "pytest.xml"),
                link("Rust tests", "approved/tests.rs"),
                link("Cargo manifest", "approved/Cargo.toml"),
                link("Locked dependencies", "approved/Cargo.lock"),
                link("Source review", "approved/review.json"),
                link("Cargo log", "cargo.log"),
                link("Cargo evidence", "cargo.json"),
                link("Result data", "results.json"),
            ),
        )
    )
    (attempt / "report.html").write_text(
        render_page(
            "report",
            target=escape(target),
            platform=escape(platform.system()),
            attempt_label=(
                f" · Attempt {escape(metadata['attempt_number'])}"
                if "attempt_number" in metadata
                else ""
            ),
            runtime=(
                (
                    "Cargo test · Tauri MockRuntime · No native window or WebView2"
                    if metadata.get("mock_runtime")
                    else "Cargo test · Rust library functions"
                )
                if cargo
                else "Headless Chromium · Playwright pytest · "
                + escape(
                    (metadata.get("runtime") or "web").replace(
                        "tauri-mock", "Browser UI with mocked IPC"
                    )
                )
            ),
            test_heading="Rust test" if cargo else "Pytest ID",
            scope_heading="Function" if cargo else "Requirement",
            scope_label="functions had a test result"
            if cargo
            else "requirements had an executed assertion",
            gap_label="functions" if cargo else "requirements",
            metrics=metrics,
            recommendations=recommendations,
            covered=len(covered),
            requirements=len(requirements),
            gaps=escape(", ".join(gaps) or "None in this suite"),
            cost=metadata.get("cost_microusd", 0) / 1_000_000,
            rows="".join(rows),
            summary_links=summary_links,
        ),
        encoding="utf-8",
    )
