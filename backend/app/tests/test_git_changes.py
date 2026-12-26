"""Local disposable Git history, with no network or user identity required."""

import os
import subprocess

import pytest

from backend.app.git_changes import changes


@pytest.fixture
def history(tmp_path, monkeypatch):
    for key in tuple(os.environ):
        if key.upper().startswith("GIT_"):
            monkeypatch.delenv(key)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "empty-config"))
    repo = tmp_path / "sample repo"
    repo.mkdir()

    def git(*args):
        return (
            subprocess.check_output(
                [
                    "git",
                    "-c",
                    "user.name=QA",
                    "-c",
                    "user.email=qa@example.invalid",
                    "-c",
                    "commit.gpgsign=false",
                    *args,
                ],
                cwd=repo,
            )
            .decode()
            .strip()
        )

    git("init", "--quiet")
    for name in ("old file", "gone", "modified"):
        (repo / name).write_text(name, encoding="utf-8")
    git("add", ".")
    git("commit", "-qm", "first")
    base = git("rev-parse", "HEAD")
    git("tag", "before")
    (repo / "old file").rename(repo / "café file")
    (repo / "gone").unlink()
    (repo / "modified").write_text("after", encoding="utf-8")
    (repo / "new file").write_text("added", encoding="utf-8")
    git("add", "-A")
    git("commit", "-qm", "second")
    head = git("rev-parse", "HEAD")
    (repo / "uncommitted").write_text("ignored", encoding="utf-8")
    git("add", "uncommitted")
    git("config", "diff.external", "invalid-external-command")
    return repo, base, head


def test_changes_only_compare_commits(history, monkeypatch):
    repo, base, head = history
    monkeypatch.setenv("GIT_DIR", str(repo / "wrong"))
    result = changes(repo, "before", "HEAD")
    assert result["base"] == base
    assert result["head"] == head
    assert sorted(result["files"], key=lambda file: file["path"]) == [
        {"path": "café file", "status": "R", "old_path": "old file"},
        {"path": "gone", "status": "D"},
        {"path": "modified", "status": "M"},
        {"path": "new file", "status": "A"},
    ]
    assert changes(repo, head, head)["files"] == []


def test_requires_root_and_valid_commits(history):
    repo, base, head = history
    nested = repo / "subdirectory"
    nested.mkdir()
    for path in (nested, repo / ".git", repo.parent):
        with pytest.raises(ValueError):
            changes(path, base, head)
    for ref in ("--help", "private-missing-ref", "HEAD^{tree}", "", "HEAD:modified"):
        with pytest.raises(ValueError) as exc:
            changes(repo, ref, "HEAD")
        assert "private-missing-ref" not in str(exc.value)
        assert str(repo) not in str(exc.value)


def test_dashboard_comparison_uses_both_revisions(history, tmp_path):
    import json

    from backend.app.dashboard import build

    repo, _, _ = history

    def git(*args):
        subprocess.run(
            ["git", "-c", "user.name=QA", "-c", "user.email=qa@example.invalid", *args],
            cwd=repo,
            check=True,
        )

    src = repo / "client.ts"
    src.write_text("invoke('gone')", encoding="utf-8")
    git("add", "client.ts")
    git("commit", "-qm", "old command")
    src.write_text("invoke('fresh')", encoding="utf-8")
    git("commit", "-qam", "new command")
    src.write_text("invoke('dirty')", encoding="utf-8")
    cases = tmp_path / "cases.json"
    cases.write_text(
        json.dumps(
            [
                {"id": cmd.upper(), "expected_command": cmd}
                for cmd in ("gone", "fresh", "dirty")
            ]
        ),
        encoding="utf-8",
    )
    output = build(tmp_path / "runs", repo, "HEAD~1", "HEAD", cases)
    payload = (
        output.read_text(encoding="utf-8")
        .split('id="data">', 1)[1]
        .split("</script>", 1)[0]
    )
    model = json.loads(payload)
    assert model["source"][0]["name"] == "dirty"
    assert model["git"]["files"][0]["cases"] == ["FRESH", "GONE"]
    assert src.read_text(encoding="utf-8") == "invoke('dirty')"
