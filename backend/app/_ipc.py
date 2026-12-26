"""Copied into standalone Tauri tests. Uses the same Playwright dependency as replay."""

import re

from playwright.sync_api import Error as BrowserError

MOCK_VERSION = "2.13.0"


def valid_shape(value):
    if isinstance(value, dict):
        return all(valid_shape(child) for child in value.values())
    if isinstance(value, list):
        return all(valid_shape(child) for child in value)
    return value in ("string", "number", "boolean", "null")


def valid_ipc(state, *, final=True):
    return (
        isinstance(state, dict)
        and set(state) - {"buildId"} == {"version", "calls", "blocked"}
        and (
            "buildId" not in state
            or (
                isinstance(state["buildId"], str)
                and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", state["buildId"])
            )
        )
        and state["version"] == MOCK_VERSION
        and state["blocked"] is False
        and isinstance(state["calls"], list)
        and (not final or bool(state["calls"]))
        and all(
            isinstance(call, dict)
            and set(call) - {"resultShape"} == {"command", "shape"}
            and ("resultShape" not in call or valid_shape(call["resultShape"]))
            and isinstance(call["command"], str)
            and bool(call["command"])
            and isinstance(call["shape"], dict)
            and valid_shape(call["shape"])
            for call in state["calls"]
        )
    )


def observe_click(page, label):
    # Capture the boundary when the trusted click is dispatched, after Playwright
    # has finished waiting for actionability. Ignore unrelated startup work.
    button = page.get_by_role("button", name=label, exact=True)
    return button.evaluate_handle("""button => {
        const boundary = {count: null};
        button.addEventListener('click', event => {
            if (event.isTrusted) boundary.count = window.__QA_TAURI__?.calls?.length;
        }, {capture: true, once: true});
        return boundary;
    }""")


def matches_command(state, command, offset, contract=None):
    return (
        type(offset) is int
        and 0 <= offset < len(state["calls"])
        and any(call["command"] == command for call in state["calls"][offset:])
        and (
            contract is None
            or all(
                call["shape"] == contract["payload"]
                and call.get("resultShape") == contract["result"]
                for call in state["calls"][offset:]
                if call["command"] == command
            )
        )
    )


def verified_ipc(case, record):
    state = record.get("ipc")
    return (
        valid_ipc(state)
        and (not case.get("build_id") or case["build_id"] == state.get("buildId"))
        and (
            not case.get("expected_command")
            or matches_command(
                state,
                case["expected_command"],
                record.get("ipc_before_click"),
                case.get("ipc_contract"),
            )
        )
    )


class IPCBlocked(RuntimeError):
    """Only fixed, safe messages are included in case evidence."""


def check_ipc(page, record, *, final=False, marker=None, case=None):
    case = case or {}
    record.pop("ipc", None)
    try:
        state = page.evaluate("() => window.__QA_TAURI__")
        same_harness = marker is None or marker.evaluate(
            "original => original === window.__QA_TAURI__"
        )
    except BrowserError:
        same_harness = False
    if not same_harness:
        reason = "Mocked IPC harness changed or became unavailable during replay."
    elif not valid_ipc(state, final=False):
        if isinstance(state, dict) and state.get("blocked") is True:
            reason = "Mocked IPC rejected a command, payload or event."
        else:
            reason = "Mocked IPC harness is missing or incompatible."
    elif case.get("build_id") and state.get("buildId") != case["build_id"]:
        reason = "Mocked IPC build differs from the reviewed build."
    elif (
        final
        and case.get("expected_command")
        and not matches_command(
            state,
            case["expected_command"],
            record.get("ipc_before_click"),
            case.get("ipc_contract"),
        )
    ):
        reason = (
            "Mocked IPC argument or result shape differs from the reviewed contract."
            if matches_command(
                state, case["expected_command"], record.get("ipc_before_click")
            )
            else "Expected mocked IPC command was absent after the click."
        )
    elif final and not state["calls"]:
        reason = "No mocked IPC command completed."
    else:
        if final:
            record["ipc"] = state
        return
    record.update(assertion_passed=False, status="blocked", details=reason)
    record.setdefault("activity", []).append(reason)
    raise IPCBlocked(reason)
