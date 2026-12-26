"""Build a local, read-only QA dashboard from saved attempts and optional source."""

import argparse
import json
import sys
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote

from frontend.render import render_page

from .runner import verify_evidence

ROOT = Path(__file__).resolve().parents[2]


def history(root: Path):
    rows = []
    for path in root.rglob("results.json"):
        directory = path.parent
        relative = directory.relative_to(root)
        if not relative.parts or not (directory / "approved").is_dir():
            continue
        if any(
            p.is_symlink()
            for p in (
                path,
                directory / "approved",
                directory / "evidence",
                directory / "pytest.xml",
            )
        ) or any(p.is_symlink() for p in (directory / "approved").iterdir()):
            continue
        group = relative.parts[0]
        category = {"benchmark": "Benchmark", "tauri-synthetic": "Synthetic IPC"}.get(
            group, "Session"
        )
        cargo = group == "cargo" or (directory / "cargo.json").exists()
        if cargo:
            category = "Cargo"
        report = directory / "report.html"
        href = (
            quote(report.relative_to(root).as_posix())
            if report.is_file() and not report.is_symlink()
            else ""
        )
        row = {
            "path": relative.as_posix(),
            "group": category,
            "date": datetime.fromtimestamp(path.stat().st_mtime, UTC).strftime(
                "%Y-%m-%d %H:%M"
            ),
            "href": href,
            "status": "Unverified",
            "counts": {},
            "cases": [],
        }
        try:
            if cargo:
                from .cargo_runner import mock_runtime, verify_cargo

                results = verify_cargo(directory)
                if mock_runtime((directory / "approved/Cargo.toml").read_bytes()):
                    row["group"] = "Cargo · Tauri MockRuntime"
            else:
                results = verify_evidence(directory)
            if results == json.loads(path.read_bytes()) and href:
                counts = Counter(r["status"] for r in results)
                row.update(
                    counts=dict(counts),
                    status=next(
                        (
                            s.title()
                            for s in ("failed", "blocked", "skipped")
                            if counts[s]
                        ),
                        "Passed",
                    ),
                    cases=[{"id": r["id"], "status": r["status"]} for r in results],
                )
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass  # Keep damaged attempts visible without counting their claims.
        rows.append(row)
    return sorted(rows, key=lambda r: (r["date"], r["path"]), reverse=True)


def inventory(entries):
    kinds = defaultdict(set)
    for entry in entries:
        kinds[entry["name"]].add(entry["kind"])
    findings = []
    for entry in entries:
        kind = entry["kind"]
        note = ""
        if kind == "invoke":
            missing = {"handler", "command"} - kinds[entry["name"]]
            if entry["name"].startswith("plugin:"):
                note = "Plugin contract needs review"
            elif missing:
                note = "No matching " + " or ".join(sorted(missing)) + " found"
            else:
                note = "Command and handler found"
        elif kind == "uncertain":
            note = "Review manually"
        elif kind == "command" and "handler" not in kinds[entry["name"]]:
            note = "No registration found"
        findings.append({**entry, "note": note})
    return findings


def impact(entries, files, cases):
    """Suggest cases by observed command names or exact source evidence only."""
    uncertain = set()
    commands = defaultdict(set)
    for row in entries:
        if row["kind"] == "uncertain":
            uncertain.add(row["path"])
        if row["kind"] in {"invoke", "handler", "command"}:
            commands[row["path"]].add(row["name"])
    by_command = defaultdict(set)
    by_path = defaultdict(set)
    for case in cases:
        if case.get("expected_command"):
            by_command[case["expected_command"]].add(case["id"])
        if case.get("command"):
            by_command[case["command"].split("::")[-1]].add(case["id"])
        for ref in case.get("evidence", []):
            if ref.startswith("candidate:"):
                by_path[ref.removeprefix("candidate:").rsplit(":", 1)[0]].add(
                    case["id"]
                )
    output = []
    for change in files:
        paths = {change["path"]}
        if change.get("old_path"):
            paths.add(change["old_path"])
        names = set().union(*(commands[p] for p in paths))
        suggested = set().union(*(by_command[n] for n in names))
        direct = set().union(*(by_path[p] for p in paths))
        reason = []
        if paths & uncertain:
            reason.append("Incomplete source match")
        if suggested:
            reason.append("Case command match")
        if direct:
            reason.append("Source reference")
        if any(
            p.startswith("src-tauri/capabilities/") or p.endswith("tauri.conf.json")
            for p in paths
        ):
            reason.append("Review permissions and app configuration")
        if change["status"] in {"D", "R"}:
            reason.append("Check removed or moved references")
        output.append(
            {
                **change,
                "commands": sorted(names),
                "cases": sorted(suggested | direct),
                "reason": " · ".join(reason),
            }
        )
    return output


def build(root: Path, repo=None, base=None, head="HEAD", cases=None):
    root = root.resolve()
    if repo is None and (base or cases):
        raise ValueError("Supply --repo for source analysis")
    if cases and not base:
        raise ValueError("Supply --base to map cases to a Git comparison")
    entries = []
    comparison = None
    if repo:
        from .source_scan import scan

        if repo.is_symlink() or repo.is_junction():
            raise ValueError("Supply the real project directory")
        repo = repo.resolve(strict=True)
        if not repo.is_dir():
            raise ValueError("Expected a project directory")
        entries = inventory(scan(repo))
        if base:
            from .git_changes import changed_symbols, changes

            comparison = changes(repo, base, head)
            suite = json.loads(cases.read_bytes()) if cases else []
            if not isinstance(suite, list) or any(
                not isinstance(c, dict)
                or not isinstance(c.get("id"), str)
                or not isinstance(c.get("expected_command", ""), str)
                or not isinstance(c.get("command", ""), str)
                or not isinstance(c.get("evidence", []), list)
                or not all(isinstance(r, str) for r in c.get("evidence", []))
                for c in suite
            ):
                raise ValueError("Expected a cases.json array with case IDs")
            comparison["files"] = impact(
                changed_symbols(repo, comparison), comparison["files"], suite
            )
    data = {
        "runs": history(root),
        "source": entries,
        "project": repo.name if repo else None,
        "git": comparison,
    }
    payload = json.dumps(data, ensure_ascii=True).replace("<", "\\u003c")
    js = (ROOT / "frontend/src/dashboard.js").read_text(encoding="utf-8")
    page = render_page("dashboard", payload=payload, js=js)
    root.mkdir(parents=True, exist_ok=True)
    output = root / "dashboard.html"
    if output.is_symlink():
        raise ValueError("Refusing to replace a linked dashboard")
    output.write_text(page, encoding="utf-8")
    return output


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--repo", type=Path, help="Tauri working tree to inventory")
    cli.add_argument("--base", help="Base Git commit or ref")
    cli.add_argument("--head", help="Head Git commit or ref (default HEAD)")
    cli.add_argument(
        "--cases", type=Path, help="Reviewed cases.json for regression suggestions"
    )
    args = cli.parse_args()
    if args.head and not args.base:
        cli.error("--head requires --base")
    try:
        print(
            build(ROOT / "runs", args.repo, args.base, args.head or "HEAD", args.cases)
        )
    except (OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
