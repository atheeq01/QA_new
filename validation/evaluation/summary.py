"""Build an offline comparison only after independently scoring both attempts."""

import json
from html import escape
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from frontend.render import render_page

from .score import main as score


def publish(root: Path):
    files = [root / build / "results.json" for build in ("clean", "buggy")]
    score(files)
    clean, buggy = [
        {r["id"]: r for r in json.loads(path.read_bytes())} for path in files
    ]
    rows = []
    for key, control in clean.items():
        changed = buggy[key]
        cells = []
        for build, row in (("clean", control), ("buggy", changed)):
            cells.append(
                f'<td><a href="{build}/{escape(row["screenshot"])}">{escape(row["actual"])}</a></td>'
            )
        finding = "Detected" if changed["status"] == "failed" else "Control passed"
        rows.append(
            f'<tr><th>{escape(key.replace("_", " ").capitalize())}</th>{"".join(cells)}<td class="{changed["status"]}">{finding}</td></tr>'
        )
    html = render_page("benchmark", rows="".join(rows))
    (root / "index.html").write_text(html, encoding="utf-8")
    with ZipFile(root / "evidence.zip", "w", ZIP_DEFLATED) as archive:
        for path in root.rglob("*"):
            if path.is_file() and path.suffix in {
                ".html",
                ".json",
                ".png",
                ".xml",
                ".py",
                ".log",
                ".ini",
            }:
                archive.write(path, path.relative_to(root))
