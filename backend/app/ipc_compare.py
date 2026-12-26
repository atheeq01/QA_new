"""Compare reviewed browser IPC shapes with passed Rust function examples offline."""

import argparse
import json
import sys
from pathlib import Path

from .cargo_runner import verify_cargo
from .runner import verify_evidence


def _shape(value):
    return {str: "string", int: "number", bool: "boolean", type(None): "null"}[
        type(value)
    ]


def _difference(case, rust):
    contract = case.get("ipc_contract")
    if not contract or contract.get("rust_args") is None:
        return "Missing reviewed contract or Rust argument order"
    if not rust:
        return "No Rust example with this case ID"
    if case["expected_command"] != rust["command"].split("::")[-1]:
        return "Command names differ"
    if [contract["payload"][name] for name in contract["rust_args"]] != [
        _shape(value) for value in rust["args"]
    ]:
        return "Argument types differ"
    if contract["result"] != _shape(rust["expected"]):
        return "Result types differ"
    return ""


def _load(attempt, verify):
    results = verify(attempt)
    if results != json.loads((attempt / "results.json").read_bytes()):
        raise ValueError("Saved results no longer match the evidence")
    cases = json.loads((attempt / "approved/cases.json").read_bytes())
    return {
        case["id"]: (case, result["status"])
        for case, result in zip(cases, results, strict=True)
    }


def compare(browser: Path, cargo: Path):
    if (
        json.loads((browser / "approved/manifest.json").read_bytes()).get("runtime")
        != "tauri-mock"
    ):
        raise ValueError("Expected a Tauri mock browser attempt")
    ui = _load(browser, verify_evidence)
    native = _load(cargo, verify_cargo)
    rows = []
    for key, (case, status) in ui.items():
        rust, rust_status = native.get(key, (None, None))
        reason = _difference(case, rust)
        if status != "passed" or (rust and rust_status != "passed"):
            reason = "Both attempts must have passing evidence"
        rows.append(
            {
                "id": key,
                "command": case.get("expected_command"),
                "matched": not reason,
                "reason": reason,
            }
        )
    return {
        "checks": rows,
        "unused_rust_cases": sorted(native.keys() - ui.keys()),
        "scope": "Example types only. Mocked IPC and Rust functions ran separately.",
    }


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("browser", type=Path)
    cli.add_argument("cargo", type=Path)
    args = cli.parse_args()
    try:
        report = compare(args.browser, args.cargo)
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2))
    return int(any(not r["matched"] for r in report["checks"]))


if __name__ == "__main__":
    raise SystemExit(main())
