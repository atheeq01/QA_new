"""Index only explicitly supplied plain-text context. Never execute target code."""

import re
from hashlib import sha256
from pathlib import Path


def collect(request):
    paths = [request.ba_report, request.diff]
    for name in (
        "requirements.md",
        "README.md",
        "package.json",
        "src-tauri/tauri.conf.json",
    ):
        path = request.repo / name
        if path.is_file() and path.resolve().is_relative_to(request.repo):
            paths.append(path)
    sources = []
    for path in dict.fromkeys(filter(None, paths)):
        if path.suffix.lower() not in {".txt", ".md", ".json", ".patch", ".diff"}:
            continue
        with path.open("rb") as stream:
            raw = stream.read(256 * 1024)
        text = raw.decode("utf-8", errors="replace").splitlines()
        # Link candidate lines for review, never interpret a line as an action.
        refs = {}
        for key, requirement in request.criteria.items():
            words = set(re.findall(r"[a-z]{5,}", requirement.lower()))
            hits = [
                i
                for i, line in enumerate(text, 1)
                if words.intersection(re.findall(r"[a-z]{5,}", line.lower()))
            ]
            if hits:
                refs[key] = hits[:3]
        sources.append(
            {
                "file": Path(path).name,
                "excerpt_sha256": sha256(raw).hexdigest(),
                "lines": refs,
            }
        )
    return sources
