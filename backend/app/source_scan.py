"""Bounded, read-only Tauri inventory. A lexical match is a candidate, not execution."""

import os
import re
from pathlib import Path

_SKIP = {
    "target",
    "node_modules",
    "vendor",
    "dist",
    "build",
    "coverage",
    "__pycache__",
    "generated",
    "out",
    "gen",
    "bower_components",
}
_FRONTEND = {
    ".js",
    ".jsx",
    ".ts",
    ".tsx",
    ".mjs",
    ".cjs",
    ".mts",
    ".cts",
    ".vue",
    ".svelte",
}
_MAX_FILE = 512 * 1024
_MAX_BYTES = 16 * 1024 * 1024
_MAX_ENTRIES = 20000
_MAX_FINDINGS = 5000
_IDENT = re.compile(r"[A-Za-z_$][A-Za-z0-9_$]{0,127}")
_NAME = re.compile(r"[A-Za-z0-9_./:|$-]{1,128}")
_TOKEN = re.compile(r"""\s+|//[^\n]*|/\*|<!--|[A-Za-z_$][A-Za-z0-9_$]*|::|.""")
_STRING = {
    quote: re.compile(rf"{quote}(?:[^\\{quote}]++|\\.)*+{quote}", re.DOTALL)
    for quote in ("'", '"', "`")
}
_RAW = re.compile('r(#{0,32})"')


def _tokens(text, rust):
    """Skip comments and keep strings opaque, retaining one-based line numbers."""
    pos, line = 0, 1
    while pos < len(text):
        token = _TOKEN.match(text, pos)[0]
        end = pos + len(token)
        raw = _RAW.match(text, pos) if rust and token == "r" else None
        if raw:
            closing = '"' + raw[1]
            offset = text.find(closing, raw.end())
            if offset < 0:
                break
            end = offset + len(closing)
            token = '""'
        elif token in _STRING and not (rust and token == "'"):
            literal = _STRING[token].match(text, pos)
            if not literal:
                break
            token, end = literal[0], literal.end()
        elif token in ("/*", "<!--"):
            marker = "*/" if token == "/*" else "-->"
            offset = text.find(marker, end)
            if offset < 0:
                break
            end = offset + len(marker)
            token = " "
        if not token.isspace() and not token.startswith("//"):
            yield token, line
        line += text.count("\n", pos, end)
        pos = end


def _rust(words, lines):
    aliases = {"command"}
    for i, word in enumerate(words):
        if word == "command" and words[i + 1 : i + 2] == ["as"] and i + 2 < len(words):
            aliases.add(words[i + 2])
        if word == "#" and words[i + 1 : i + 2] == ["["]:
            start = i + 2
            if words[start : start + 2] == ["tauri", "::"]:
                start += 2
            if start >= len(words) or words[start] not in aliases:
                continue
            for j in range(start + 1, min(start + 64, len(words) - 1)):
                if words[j] in {";", "{", "}"}:
                    break
                if words[j] == "fn" and _IDENT.fullmatch(words[j + 1]):
                    yield "command", words[j + 1], lines[j]
                    break
        if word != "generate_handler" or words[i + 1 : i + 3] != ["!", "["]:
            continue
        start = i + 3
        for j in range(start, len(words)):
            if words[j] in {";", "[", "{"}:
                yield "uncertain", "handler", lines[j]
                break
            if words[j] not in {",", "]"}:
                continue
            if j > start:
                if _IDENT.fullmatch(words[j - 1]):
                    yield "handler", words[j - 1], lines[j - 1]
                else:
                    yield "uncertain", "handler", lines[start]
            if words[j] == "]":
                break
            start = j + 1


def _frontend(words, lines):
    calls = {"invoke": "invoke", "listen": "listen", "emit": "emit", "emitTo": "emit"}
    targeted = {"emitTo"}
    for i, word in enumerate(words):
        if word == "import" and words[i + 1 : i + 2] == ["{"]:
            for j in range(i + 2, min(i + 128, len(words) - 2)):
                if words[j] in {"}", ";"}:
                    break
                if words[j] in calls and words[j + 1] == "as":
                    calls[words[j + 2]] = calls[words[j]]
                    if words[j] in targeted:
                        targeted.add(words[j + 2])
        if word not in calls or (i and words[i - 1] == "function"):
            continue
        j = i + 1
        if words[j : j + 1] == ["<"]:
            depth = 1
            j += 1
            while depth and j < min(len(words), i + 128):
                depth += (words[j] == "<") - (words[j] == ">")
                j += 1
        if words[j : j + 1] != ["("]:
            continue
        j += 1
        if word in targeted:
            if words[j + 1 : j + 2] != [","]:
                yield "uncertain", "emit", lines[i]
                continue
            j += 2
        arg = words[j] if j < len(words) else ""
        if (
            arg.startswith(("'", '"', "`"))
            and _NAME.fullmatch(arg[1:-1])
            and words[j + 1 : j + 2] in ([","], [")"])
        ):
            yield calls[word], arg[1:-1], lines[i]
        else:
            yield "uncertain", calls[word], lines[i]


def source_symbols(raw: bytes, rust: bool):
    """Read symbols from one source blob without resolving the path on disk."""
    if b"\0" in raw:
        yield "uncertain", "unreadable", 1
        return
    words, lines = [], []
    for word, line in _tokens(raw.decode("utf-8"), rust):
        words.append(word)
        lines.append(line)
    yield from (_rust if rust else _frontend)(words, lines)


def source_path(path):
    return path.suffix in _FRONTEND | {".rs"} and not any(
        part.startswith(".") or part in _SKIP for part in path.parts
    )


def _inspect(path, size, relative):
    name = path.name
    if name in {"tauri.conf.json", "tauri.conf.json5", "Tauri.toml"} or re.fullmatch(
        r"tauri\.[a-z]+\.conf\.json5?", name
    ):
        yield "config", name, 1
    elif "capabilities" in relative.parts and path.suffix in {".json", ".toml"}:
        yield "capability", name, 1
    elif path.suffix in _FRONTEND | {".rs"}:
        if size > _MAX_FILE:
            yield "uncertain", "size-limit", 1
            return
        with path.open("rb") as stream:
            raw = stream.read(size + 1)
        if len(raw) != size or b"\0" in raw:
            yield "uncertain", "unreadable", 1
            return
        yield from source_symbols(raw, path.suffix == ".rs")


def scan(repo: Path) -> list[dict]:
    """Inventory source locations without running builds or following links."""
    if repo.is_symlink() or repo.is_junction() or not repo.is_dir():
        raise ValueError("Expected a project directory, not a symlink")
    results = []
    entries = total = 0
    for folder, dirs, files in os.walk(repo, followlinks=False):
        base = Path(folder)
        entries += len(dirs) + len(files)
        if entries > _MAX_ENTRIES or len(base.relative_to(repo).parts) > 64:
            results.append(
                {"kind": "uncertain", "name": "scan-limit", "path": ".", "line": 1}
            )
            break
        dirs[:] = sorted(
            d
            for d in dirs
            if not d.startswith(".")
            and d not in _SKIP
            and not (base / d).is_symlink()
            and not (base / d).is_junction()
        )
        for filename in sorted(files):
            path = base / filename
            relative = path.relative_to(repo).as_posix()
            if filename.startswith(".") or path.is_symlink() or not path.is_file():
                continue
            try:
                size = path.stat().st_size
                if path.suffix in _FRONTEND | {".rs"} and size <= _MAX_FILE:
                    total += size
                if total > _MAX_BYTES:
                    results.append(
                        {
                            "kind": "uncertain",
                            "name": "scan-limit",
                            "path": relative,
                            "line": 1,
                        }
                    )
                    return results
                for kind, name, line in _inspect(path, size, path.relative_to(repo)):
                    results.append(
                        {"kind": kind, "name": name, "path": relative, "line": line}
                    )
                    if len(results) >= _MAX_FINDINGS:
                        results.append(
                            {
                                "kind": "uncertain",
                                "name": "scan-limit",
                                "path": relative,
                                "line": line,
                            }
                        )
                        return results
            except (OSError, UnicodeError):
                results.append(
                    {
                        "kind": "uncertain",
                        "name": "unreadable",
                        "path": relative,
                        "line": 1,
                    }
                )
    return sorted(results, key=lambda item: (item["path"], item["line"]))
