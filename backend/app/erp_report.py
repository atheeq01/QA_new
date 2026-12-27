"""Generate a standalone offline HTML report with failure cards and Bug Reports."""

from __future__ import annotations

import html
from collections import Counter
from pathlib import Path

from .cases import BugReport, CaseResult, TestCase


def _esc(value: object) -> str:
    return html.escape(str(value or ""))


def build_bug_reports(
    cases: list[TestCase],
    results: list[CaseResult],
    build_label: str = "test build",
) -> list[BugReport]:
    case_map = {c.id: c for c in cases}
    bugs: list[BugReport] = []
    for idx, res in enumerate(results, start=1):
        if res.triage_decision != "app_bug" and res.status != "FAIL":
            continue
        if res.triage_decision in ("expected_behaviour", "wrong_test"):
            continue
        case = case_map.get(res.case_id)
        steps = [f"{s.action} {s.target} {s.value}".strip() for s in case.steps] if case else []
        ev_parts = []
        for call in res.api_calls:
            ev_parts.append(f"{call.method} {call.url} -> {call.response or call.status}")
        if not ev_parts and not res.logs:
            ev_parts.append("No API or log evidence recorded.")
        bugs.append(
            BugReport(
                id=f"BUG-{idx:02d}",
                title=res.title,
                severity=case.priority if case else "High",
                build=build_label,
                steps_to_reproduce=steps,
                expected=res.expected,
                actual=res.observed,
                screenshot=res.screenshot,
                evidence="; ".join(ev_parts),
            )
        )
    return bugs


def generate_report(
    run_meta: dict,
    cases: list[TestCase],
    results: list[CaseResult],
    output_path: Path,
) -> Path:
    """Write a self-contained HTML report with warm neutral + clay styling."""
    counts = Counter(r.status for r in results)
    build_label = str(run_meta.get("build_mode", "test build"))
    test_db = str(run_meta.get("test_db", "unknown"))
    app_name = str(run_meta.get("app", "wpf")).upper()
    bugs = build_bug_reports(cases, results, build_label=build_label)

    case_map = {c.id: c for c in cases}
    rows_html = []
    for r in results:
        status_cls = "pass" if r.status == "PASS" else ("fail" if r.status == "FAIL" else "blocked")
        triage = f" · Triage: {r.triage_decision.replace('_', ' ')}" if r.triage_decision else ""
        case = case_map.get(r.case_id)
        data_html = ""
        if case and case.test_data:
            pairs = ", ".join(f"{k}={v}" for k, v in case.test_data.items() if v != "")
            if pairs:
                data_html = f'<div class="muted">Test data: {_esc(pairs)}</div>'
        rows_html.append(
            f'<div class="row"><div><span>{_esc(r.requirement)} · {_esc(r.title)}</span>{data_html}</div>'
            f'<strong class="{status_cls}">{_esc(r.status_label)}{_esc(triage)}</strong></div>'
        )

    cards_html = []
    for r in results:
        if r.status == "PASS":
            continue
        api_html = ""
        if r.api_calls:
            lines = "\n".join(
                f"{_esc(c.method)} {_esc(c.url)}\n<span class='accent'>{_esc(c.response or c.status)}</span>"
                for c in r.api_calls
            )
            api_html = f"<h4>API call</h4><pre>{lines}</pre>"
        else:
            api_html = "<p class='muted'>No API call evidence recorded.</p>"

        log_html = ""
        if r.logs:
            lines = "\n".join(f"{_esc(entry.timestamp)} {_esc(entry.level)} {_esc(entry.message)}" for entry in r.logs)
            log_html = f"<h4>Log</h4><pre>{lines}</pre>"
        else:
            log_html = "<p class='muted'>No log evidence recorded.</p>"

        steps_html = ""
        if r.steps_log:
            step_lines = "\n".join(
                f"{_esc(s.get('timestamp', ''))} {_esc(s.get('action', ''))} {_esc(s.get('target', ''))} ({_esc(s.get('status', ''))})"
                for s in r.steps_log
            )
            steps_html = f"<h4>Runner steps</h4><pre>{step_lines}</pre>"

        shot_html = ""
        if r.screenshot:
            shot_html = (
                f'<div class="shot"><img src="{_esc(r.screenshot)}" alt="{_esc(r.screenshot_caption)}" '
                f'style="max-width:100%;border-radius:8px;" /><div class="muted">{_esc(r.screenshot_caption)}</div></div>'
            )

        cause = (
            f"<p>Possible cause, not yet proven: {_esc(r.possible_cause)}</p>"
            if r.possible_cause
            else "<p>Possible cause, not yet proven: inspect app logs and screen state.</p>"
        )
        triage_badge = (
            f"<p><strong>Tester decision:</strong> {_esc(r.triage_decision.replace('_', ' '))}</p>"
            if r.triage_decision
            else ""
        )
        cards_html.append(
            f'<section class="card">'
            f"<h3>{_esc(r.title)}</h3>"
            f"<p>{_esc(r.summary)}</p>"
            f"<p><strong>Expected:</strong> {_esc(r.expected)}<br><strong>Observed:</strong> {_esc(r.observed)}</p>"
            f"{api_html}{log_html}{steps_html}{shot_html}{cause}{triage_badge}"
            f"</section>"
        )

    bug_html = ""
    if bugs:
        items = []
        for b in bugs:
            steps = "".join(f"<li>{_esc(s)}</li>" for s in b.steps_to_reproduce)
            items.append(
                f'<section class="card">'
                f"<h3>{_esc(b.id)}: {_esc(b.title)} ({_esc(b.severity)})</h3>"
                f"<p><strong>Build:</strong> {_esc(b.build)} · <strong>Evidence:</strong> {_esc(b.evidence)}</p>"
                f"<ol>{steps}</ol>"
                f"<p><strong>Expected:</strong> {_esc(b.expected)}<br><strong>Actual:</strong> {_esc(b.actual)}</p>"
                f"</section>"
            )
        bug_html = "<h2>Bug Reports</h2>" + "".join(items)

    html_doc = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>ERP QA Report</title>
<style>
  :root {{
    --bg: #faf9f5; --card: #ffffff; --border: #d9d7cd; --code: #f0eee6;
    --text: #141413; --muted: #5e5d59; --accent: #a8502f; --pass: #1f5fad; --fail: #a13d00;
  }}
  [data-theme="dark"] {{
    --bg: #262624; --card: #30302e; --border: #4a4945; --code: #1f1e1d;
    --text: #faf9f5; --muted: #c2c0b6; --accent: #e08a68; --pass: #8ab8f0; --fail: #ffb080;
  }}
  body {{ font-family: Inter, system-ui, sans-serif; background: var(--bg); color: var(--text); max-width: 820px; margin: 40px auto; padding: 0 20px; line-height: 1.5; }}
  h1, h2 {{ font-family: "Source Serif 4", Georgia, serif; }}
  .card {{ background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 20px; margin-bottom: 16px; }}
  .row {{ display: flex; justify-content: space-between; padding: 12px 0; border-bottom: 1px solid var(--border); }}
  .row:last-child {{ border-bottom: 0; }}
  .pass {{ color: var(--pass); }} .fail {{ color: var(--fail); }} .blocked {{ color: var(--muted); }}
  .accent {{ color: var(--fail); }} .muted {{ color: var(--muted); font-size: 0.9rem; }}
  pre {{ background: var(--code); border-radius: 8px; padding: 12px; overflow-x: auto; font-family: ui-monospace, SFMono-Regular, monospace; font-size: 0.88rem; }}
  .shot {{ background: var(--code); border-radius: 8px; padding: 12px; text-align: center; margin: 12px 0; }}
  button {{ background: var(--card); border: 1px solid var(--border); color: var(--text); padding: 6px 12px; border-radius: 8px; cursor: pointer; float: right; }}
</style>
</head>
<body>
<button onclick="document.documentElement.dataset.theme = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark'">Toggle theme</button>
<h1>ERP QA Results Report</h1>
<p class="muted">App: {_esc(app_name)} · Test database: {_esc(test_db)} · Build: {_esc(build_label)} · Pass: {counts['PASS']} · Fail: {counts['FAIL']} · Blocked: {counts['BLOCKED']}</p>
<section class="card">{''.join(rows_html)}</section>
{''.join(cards_html)}
{bug_html}
</body>
</html>"""

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(html_doc, encoding="utf-8")
    return output_path
