"""Tests for multi-step ERP test case schema, validation, redaction, and approval digests."""

import pytest
from pydantic import ValidationError

from backend.app.cases import (
    Check,
    Step,
    TestCase,
    redact_text,
    require_test_database,
    suite_digest,
    validate_suite,
)


def _sample_case(**overrides) -> TestCase:
    data = {
        "id": "TC-01",
        "title": "Add a valid customer",
        "requirement": "REQ-01",
        "app": "wpf",
        "steps": [
            Step(action="fill", target="NameTextBox", value="Test Customer 001"),
            Step(action="click", target="SaveButton"),
        ],
        "checks": [
            Check(type="visible_text", target="StatusText", equals="Saved"),
        ],
        "expected": "Saved and listed",
    }
    data.update(overrides)
    return TestCase(**data)


def test_reject_unknown_action():
    with pytest.raises(ValidationError):
        Step(action="drag_and_drop", target="Grid")  # type: ignore[arg-type]


def test_fill_requires_value():
    with pytest.raises(ValidationError):
        Step(action="fill", target="NameTextBox", value="")


def test_reject_case_without_checks():
    with pytest.raises(ValidationError):
        _sample_case(checks=[])


def test_validate_suite_rejects_duplicates():
    with pytest.raises(ValueError, match="Duplicate"):
        validate_suite([_sample_case(id="TC-01"), _sample_case(id="tc-01")])


def test_suite_digest_changes_on_edit():
    c1 = _sample_case()
    c2 = _sample_case(expected="Different expected result")
    assert suite_digest([c1]) != suite_digest([c2])


@pytest.mark.parametrize("bad_db", ["", "   ", "prod", "production", "ERP_PROD", "live", "erp"])
def test_require_test_database_rejects_unsafe(bad_db):
    with pytest.raises(ValueError, match="Test database is required"):
        require_test_database(bad_db)


@pytest.mark.parametrize("good_db", ["ERP_Test", "qa_customers", "dev_sandbox", "demo_db"])
def test_require_test_database_allows_safe(good_db):
    assert require_test_database(good_db) == good_db


def test_redact_text_masks_secrets_and_emails():
    raw = "POST login password=supersecret token=abc123 Authorization: Bearer xyz999 user=alice@example.com"
    clean = redact_text(raw)
    assert "supersecret" not in clean
    assert "abc123" not in clean
    assert "xyz999" not in clean
    assert "alice@example.com" not in clean
    assert "[REDACTED]" in clean
