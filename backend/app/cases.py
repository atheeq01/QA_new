"""Multi-step ERP QA test case schema, validation, redaction, and approval digests."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

CASE_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_-]{0,79}$"

_FORBIDDEN_DB_NAMES = {"prod", "production", "live", "main", "master", "erp_prod", "erp"}
_SAFE_DB_HINTS = ("test", "qa", "dev", "sandbox", "demo", "staging", "local")

_SECRET_PATTERNS = [
    (re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9._\-]+"), r"\1[REDACTED]"),
    (
        re.compile(
            r"(?i)((?:password|passwd|pwd|token|api[_-]?key|secret|authorization)\s*[:=]\s*['\"]?)([^\s'\",;&}]+)"
        ),
        r"\1[REDACTED]",
    ),
    (
        re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
        "[REDACTED_EMAIL]",
    ),
]


class Step(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["click", "fill", "select", "restart"]
    target: str = Field(min_length=1, max_length=256)
    value: str = Field(default="", max_length=2048)

    @model_validator(mode="after")
    def validate_step_value(self) -> Step:
        self.target = self.target.strip()
        if not self.target:
            raise ValueError("Step target cannot be blank")
        if self.action in ("fill", "select") and self.value == "":
            raise ValueError(f"Step action '{self.action}' requires a non-empty value")
        return self


class Check(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["visible_text", "record_in_list", "page_open"]
    target: str = Field(min_length=1, max_length=256)
    equals: str = Field(min_length=1, max_length=2048)


class ControlInfo(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=256)
    name: str = Field(min_length=1, max_length=256)
    type: str = Field(min_length=1, max_length=128)
    enabled: bool = True


class ApiCallRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    timestamp: str
    method: str
    url: str
    status: int
    expected_status: int | None = None
    response: str = ""


class LogEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    timestamp: str
    level: str
    message: str


class TestCase(BaseModel):
    __test__ = False
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=CASE_ID_PATTERN)
    title: str = Field(min_length=1, max_length=200)
    requirement: str = Field(min_length=1, max_length=128)
    app: Literal["wpf", "tauri", "web"]
    engine: Literal["auto", "flaui", "playwright", "selenium"] = "auto"
    type: Literal[
        "Positive",
        "Negative",
        "Boundary",
        "Duplicate",
        "Navigation",
        "Persistence",
        "Permission",
    ] = "Positive"
    priority: Literal["High", "Medium", "Low"] = "High"
    preconditions: list[str] = Field(default_factory=list)
    test_data: dict[str, str] = Field(default_factory=dict)
    steps: list[Step] = Field(min_length=1)
    checks: list[Check] = Field(min_length=1)
    expected: str = Field(min_length=1, max_length=1024)
    status: Literal["Ready", "Edited", "Rejected", "Approved"] = "Ready"


class CaseResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    case_id: str
    title: str
    requirement: str
    status: Literal["PASS", "FAIL", "BLOCKED", "NEEDS_ANSWER"]
    status_label: str
    summary: str
    expected: str
    observed: str
    possible_cause: str = ""
    screenshot: str | None = None
    screenshot_caption: str = ""
    api_calls: list[ApiCallRecord] = Field(default_factory=list)
    logs: list[LogEntry] = Field(default_factory=list)
    steps_log: list[dict] = Field(default_factory=list)
    triage_decision: Literal["app_bug", "expected_behaviour", "wrong_test"] | None = None
    triage_note: str = ""


class BugReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    title: str
    severity: str
    build: str
    steps_to_reproduce: list[str]
    expected: str
    actual: str
    screenshot: str | None = None
    evidence: str


class DraftResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cases: list[TestCase] = Field(default_factory=list)
    questions: list[str] = Field(default_factory=list)
    coverage_notes: list[dict] = Field(default_factory=list)


class DocumentRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int
    kind: Literal["instructions", "ba_report", "stories"]
    name: str
    char_count: int


def validate_suite(cases: list[TestCase]) -> list[TestCase]:
    """Validate non-empty suite with unique case IDs."""
    if not cases:
        raise ValueError("Test suite must contain at least one test case.")
    seen: set[str] = set()
    validated: list[TestCase] = []
    for raw in cases:
        case = raw if isinstance(raw, TestCase) else TestCase.model_validate(raw)
        key = case.id.casefold()
        if key in seen:
            raise ValueError(f"Duplicate test case ID: {case.id}")
        seen.add(key)
        validated.append(case)
    return validated


def suite_digest(cases: list[TestCase]) -> str:
    """Deterministic SHA-256 digest of case definitions. Any content edit changes it."""
    canonical = [
        {
            "id": c.id,
            "title": c.title,
            "requirement": c.requirement,
            "app": c.app,
            "engine": c.engine,
            "type": c.type,
            "priority": c.priority,
            "preconditions": c.preconditions,
            "test_data": c.test_data,
            "steps": [s.model_dump() for s in c.steps],
            "checks": [k.model_dump() for k in c.checks],
            "expected": c.expected,
        }
        for c in cases
        if c.status != "Rejected"
    ]
    blob = json.dumps(canonical, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def require_test_database(db_name: str) -> str:
    """Refuse to run without an explicit non-production test database."""
    cleaned = (db_name or "").strip()
    if not cleaned:
        raise ValueError("Test database is required. Never run against production data.")
    lowered = cleaned.lower()
    if lowered in _FORBIDDEN_DB_NAMES:
        raise ValueError("Test database is required. Never run against production data.")
    if "prod" in lowered and not any(hint in lowered for hint in _SAFE_DB_HINTS):
        raise ValueError("Test database is required. Never run against production data.")
    if "live" in lowered and not any(hint in lowered for hint in _SAFE_DB_HINTS):
        raise ValueError("Test database is required. Never run against production data.")
    return cleaned


def redact_text(text: str) -> str:
    """Remove passwords, tokens, API keys, and emails before saving logs or reports."""
    if not text:
        return ""
    result = text
    for pattern, replacement in _SECRET_PATTERNS:
        result = pattern.sub(replacement, result)
    return result


def read_redacted_logs(log_paths: list[str] | None, max_lines: int = 50) -> list[LogEntry]:
    """Safely read tail of user-provided log files and redact sensitive values."""
    if not log_paths:
        return []
    entries: list[LogEntry] = []
    now = datetime.now(UTC).strftime("%H:%M:%S")
    for raw_path in log_paths:
        path = Path(raw_path)
        if not path.is_file():
            entries.append(
                LogEntry(
                    timestamp=now,
                    level="WARN",
                    message=f"Log file not found: {path.name}",
                )
            )
            continue
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            entries.append(
                LogEntry(
                    timestamp=now,
                    level="WARN",
                    message=f"Could not read log file: {path.name}",
                )
            )
            continue
        for line in lines[-max_lines:]:
            clean = redact_text(line.strip())
            if not clean:
                continue
            level = "ERROR" if "ERROR" in clean.upper() else "INFO"
            entries.append(LogEntry(timestamp=now, level=level, message=clean))
    return entries
