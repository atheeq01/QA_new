"""Score identical case results from the clean and alternate demo builds."""

import json
import sys
from pathlib import Path

EXPECTED = {
    "LOGIN_REJECTS_BAD_PASSWORD": "Email or password is incorrect.",
    "REGISTRATION_REQUIRES_FIELDS": "Please complete all required fields.",
    "CART_TOTAL_MATCHES_QUANTITY": "Amber tea × 3 — $24.00",
    "SEARCH_RETURNS_ALL_MATCHES": "Results: Amber tea, Canvas tote, Desk lamp",
    "LOGIN_VALID_CREDENTIALS": "Signed in",
    "LOGIN_UNKNOWN_ACCOUNT": "Email or password is incorrect.",
    "REGISTRATION_COMPLETE": "Registration complete",
    "CART_SINGLE_QUANTITY": "Amber tea × 1 — $8.00",
    "SEARCH_NO_MATCH": "Results: No matches",
    "SEARCH_SINGLE_MATCH": "Results: Ember mug",
}
DEFECTS = {
    "LOGIN_REJECTS_BAD_PASSWORD": "Signed in",
    "REGISTRATION_REQUIRES_FIELDS": "Registration complete",
    "CART_TOTAL_MATCHES_QUANTITY": "Amber tea × 3 — $8.00",
    "SEARCH_RETURNS_ALL_MATCHES": "Results: Amber tea, Canvas tote",
}


def load(path):
    rows = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(rows, list):
        raise TypeError(f"{path}: expected JSON list")
    result = {}
    root = Path(path).resolve().parent
    for row in rows:
        if not isinstance(row, dict) or row.get("id") not in EXPECTED:
            raise ValueError(f"{path}: unknown or malformed case")
        case_id = row["id"]
        if case_id in result:
            raise ValueError(f"{path}: duplicate case {case_id}")
        if row.get("status") not in ("passed", "failed", "blocked", "skipped"):
            raise ValueError(f"{path}: invalid status for {case_id}")
        for field in ("screenshot", "log"):
            evidence = row.get(field)
            if not isinstance(evidence, str) or not evidence:
                raise ValueError(f"{path}: missing {field} for {case_id}")
            p = (root / evidence).resolve()
            if not p.is_relative_to(root) or not p.is_file():
                raise ValueError(f"{path}: invalid {field} path for {case_id}")
        result[case_id] = row
    if set(result) != set(EXPECTED):
        raise ValueError(
            f"{path}: incomplete IDs: {sorted(set(EXPECTED) - set(result))}"
        )
    return result


def main(paths):
    if len(paths) != 2:
        raise ValueError("usage: score.py CLEAN_RESULTS.json BUGGY_RESULTS.json")
    from backend.app.runner import verify_evidence

    clean, buggy = map(load, paths)
    scripts = []
    for path in paths:
        root = Path(path).parent
        if verify_evidence(root) != json.loads(Path(path).read_bytes()):
            raise ValueError("Recorded results and reverified evidence differ")
        scripts.append((root / "approved/test_generated.py").read_bytes())
    if scripts[0] != scripts[1]:
        raise ValueError("Builds used different suites")
    detections = 0
    for case_id, expected in EXPECTED.items():
        c, b = clean[case_id], buggy[case_id]
        if c["status"] != "passed" or c.get("actual") != expected:
            raise ValueError(f"clean result incorrect: {case_id}")
        bug = DEFECTS.get(case_id)
        if bug:
            if b["status"] != "failed" or b.get("actual") != bug:
                raise ValueError(f"defect not demonstrated: {case_id}")
            detections += 1
        elif b["status"] != "passed" or b.get("actual") != expected:
            raise ValueError(f"unaffected control incorrect: {case_id}")
    print(
        f"Demo detections: {detections}/4; clean checks and unaffected controls passed."
    )


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (OSError, ValueError, TypeError) as exc:
        print(f"score error: {exc}", file=sys.stderr)
        raise SystemExit(2)
