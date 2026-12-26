"""Read committed filenames only, without checking out or updating the target."""

import os
import re
import subprocess
from pathlib import Path, PurePosixPath


def _git(repo: Path, *args: str) -> bytes:
    # Do not inherit a different work tree, index, object store or Git config.
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_OPTIONAL_LOCKS="0",
        GIT_NO_LAZY_FETCH="1",
        GIT_ALLOW_PROTOCOL="",
        GIT_TERMINAL_PROMPT="0",
    )
    try:
        return subprocess.run(
            ["git", "--no-pager", "--no-replace-objects", *args],
            cwd=repo,
            env=env,
            check=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=30,
        ).stdout
    except (OSError, ValueError, subprocess.SubprocessError):
        raise ValueError("Cannot read the local Git repository or revisions") from None


def _resolve(repo: Path, revision: str) -> str:
    if not isinstance(revision, str) or not revision.strip():
        raise ValueError("Supply a Git commit or reference")
    raw = _git(
        repo, "rev-parse", "--verify", "--end-of-options", revision + "^{commit}"
    )
    if not re.fullmatch(rb"(?:[0-9a-f]{40}|[0-9a-f]{64})\n", raw):
        raise ValueError("Expected one Git commit")
    return raw[:-1].decode("ascii")


def changes(repo: Path, base: str, head: str) -> dict:
    """Return A/M/D/R/T records relative to the worktree root, in Git order."""
    if _git(repo, "rev-parse", "--is-inside-work-tree", "--show-prefix") != b"true\n\n":
        raise ValueError("Supply the root of a Git worktree")
    start = _resolve(repo, base)
    end = _resolve(repo, head)
    raw = _git(
        repo,
        "diff-tree",
        "-r",
        "--no-commit-id",
        "--name-status",
        "-z",
        "--no-ext-diff",
        "--no-textconv",
        "--find-renames",
        "--ignore-submodules=none",
        start,
        end,
        "--",
    )
    files = []
    try:
        fields = iter(raw.decode("utf-8").split("\0"))
        for status in fields:
            if not status:
                break
            entry = {"status": status[0]}
            if status.startswith("R"):
                entry["old_path"] = next(fields)
            entry["path"] = next(fields)
            files.append(entry)
    except (UnicodeDecodeError, StopIteration):
        raise ValueError("Cannot read Git changes as UTF-8 paths") from None
    return {"base": start, "head": end, "files": files}


def changed_symbols(repo: Path, comparison: dict):
    """Read both sides of changed source files by blob ID, including deletions."""
    from .source_scan import source_path, source_symbols

    total = blobs = 0
    seen = set()
    for side in ("base", "head"):
        wanted = {
            row.get("old_path", row["path"]) if side == "base" else row["path"]
            for row in comparison["files"]
            if row["status"] != ("A" if side == "base" else "D")
        }
        tree = _git(repo, "ls-tree", "-rlz", comparison[side], "--")
        for record in tree.split(b"\0"):
            if not record:
                continue
            info, _, name = record.partition(b"\t")
            path = name.decode("utf-8", errors="surrogateescape")
            if path not in wanted or not source_path(PurePosixPath(path)):
                continue
            mode, kind, oid, size = info.split()
            if kind != b"blob" or mode == b"120000" or (path, oid) in seen:
                continue
            seen.add((path, oid))
            if (
                int(size) > 512 * 1024
                or total + int(size) > 16 * 1024 * 1024
                or blobs >= 256
            ):
                yield {"kind": "uncertain", "name": "scan-limit", "path": path}
                continue
            total += int(size)
            blobs += 1
            raw = _git(repo, "cat-file", "blob", oid.decode("ascii"))
            try:
                for symbol, value, _ in source_symbols(raw, path.endswith(".rs")):
                    yield {"kind": symbol, "name": value, "path": path}
            except UnicodeError:
                yield {"kind": "uncertain", "name": "unreadable", "path": path}
