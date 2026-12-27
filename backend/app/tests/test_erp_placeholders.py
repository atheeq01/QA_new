import json

import pytest

from backend.app.ai.erp_draft import _parse_draft, draft_cases
from backend.app.cases import ControlInfo, Step, resolve_placeholders

CUSTOMER_CONTROLS = [
    ControlInfo(id="NameTextBox", name="Name", type="Text box"),
    ControlInfo(id="PhoneTextBox", name="Phone", type="Text box"),
    ControlInfo(id="SaveButton", name="Save", type="Button"),
]


def _draft(value: str, target: str = "NameTextBox") -> str:
    return json.dumps(
        {
            "cases": [
                {
                    "id": "TC-01",
                    "title": "Customer",
                    "requirement": "REQ-1",
                    "app": "web",
                    "steps": [{"action": "fill", "target": target, "value": value}],
                    "checks": [
                        {
                            "type": "visible_text",
                            "target": "StatusText",
                            "equals": "Saved",
                        }
                    ],
                    "expected": "Saved",
                }
            ],
            "questions": [],
        }
    )


def test_customer_draft_rejects_unknown_and_wrong_field_placeholders():
    with pytest.raises(ValueError, match="Unknown placeholder"):
        _parse_draft(_draft("{{not_allowed}}"), CUSTOMER_CONTROLS, "web", "playwright")
    with pytest.raises(ValueError, match="name placeholder"):
        _parse_draft(_draft("{{tc01_phone}}"), CUSTOMER_CONTROLS, "web", "playwright")


def test_runtime_placeholder_resolution_does_not_execute_unknown_tokens():
    with pytest.raises(ValueError, match="Unknown placeholder"):
        resolve_placeholders("{{unknown}}", {"tc01_name": "Alice"})


def test_username_and_productname_are_not_customer_placeholder_fields():
    controls = [
        *CUSTOMER_CONTROLS,
        ControlInfo(id="Username", name="Username", type="Text box"),
        ControlInfo(id="ProductName", name="ProductName", type="Text box"),
    ]
    for target in ("Username", "ProductName"):
        parsed = _parse_draft(_draft("tester", target), controls, "web", "playwright")
        assert parsed.cases[0].steps[0].value == "tester"


def test_clear_step_cannot_have_a_value():
    with pytest.raises(ValueError):
        Step(action="clear", target="NameTextBox", value="anything")


def test_offline_customer_tc02_explicitly_clears_name_first():
    result = draft_cases("customer", CUSTOMER_CONTROLS, provider="offline")
    tc02 = next(case for case in result.cases if case.id == "TC-02")
    assert tc02.steps[0].action == "clear"
    assert tc02.steps[0].target == "NameTextBox"


def test_valid_customer_precondition_placeholder_is_accepted():
    raw = json.loads(_draft("{{tc01_name}}"))
    raw["cases"][0]["preconditions"] = ["{{tc01_name}} was saved"]
    parsed = _parse_draft(json.dumps(raw), CUSTOMER_CONTROLS, "web", "playwright")
    assert parsed.cases[0].preconditions == ["{{tc01_name}} was saved"]


@pytest.mark.parametrize(
    "value", ["{{tc01_name}}", "123", "abc", "{{tc01_phone}}9", "{{bad"]
)
def test_positive_phone_requires_only_a_valid_phone_token(value):
    with pytest.raises(ValueError):
        _parse_draft(
            _draft(value, "PhoneTextBox"), CUSTOMER_CONTROLS, "web", "playwright"
        )


def test_deliberately_invalid_phone_is_preserved():
    raw = json.loads(_draft("ABCDEF", "PhoneTextBox"))
    raw["cases"][0].update(id="TC-03", type="Negative")
    result = _parse_draft(json.dumps(raw), CUSTOMER_CONTROLS, "web", "playwright")
    assert result.cases[0].steps[0].value == "ABCDEF"


def test_wrong_token_is_rejected_when_only_one_control_was_discovered():
    with pytest.raises(ValueError, match="name placeholder"):
        _parse_draft(
            _draft("{{tc01_phone}}"), CUSTOMER_CONTROLS[:1], "web", "playwright"
        )
