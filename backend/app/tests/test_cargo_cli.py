"""Exercise review and execution using a disposable copy of the Rust demo."""

import json
import shutil
from pathlib import Path

import pytest

from backend.app.cargo_runner import execute, prepare

DEMO = Path(__file__).resolve().parents[3] / "validation" / "rust_demo"


def snapshot(repo):
    return {
        path.relative_to(repo): path.read_bytes() if path.is_file() else None
        for path in repo.rglob("*")
    }


@pytest.fixture
def project(tmp_path):
    repo = shutil.copytree(
        DEMO,
        tmp_path / "rust demo",
        ignore=shutil.ignore_patterns("target", "Cargo.lock"),
    )
    original = snapshot(repo)
    yield repo
    assert snapshot(repo) == original


@pytest.mark.skipif(shutil.which("cargo") is None, reason="Cargo is unavailable")
@pytest.mark.parametrize("wrong_expected", [False, True], ids=["clean", "mismatch"])
def test_rust_command_results(tmp_path, project, wrong_expected):
    cases = project / "cases.json"
    if wrong_expected:
        data = json.loads(cases.read_bytes())
        addition = next(case for case in data if case["id"] == "addition")
        addition["expected"] = 13
        cases = tmp_path / "mismatch.json"
        cases.write_text(json.dumps(data), encoding="utf-8")
    review = tmp_path / "review"
    prepared = prepare(project, cases, review)
    completed = execute(review, prepared["digest"])
    attempt = Path(completed["attempt"])
    assert attempt.is_dir() and not attempt.resolve().is_relative_to(project.resolve())
    assert len(completed["results"]) == 3
    assert {item["id"]: item["status"] for item in completed["results"]} == {
        "greeting": "passed",
        "addition": "failed" if wrong_expected else "passed",
        "inversion": "passed",
    }, completed


def test_reject_unapproved_rust_tests(tmp_path, project):
    review = tmp_path / "review"
    digest = prepare(project, project / "cases.json", review)["digest"]
    wrong = ("1" if digest[0] == "0" else "0") + digest[1:]
    with pytest.raises(PermissionError):
        execute(review, wrong)
    with (review / "tests.rs").open("a", encoding="utf-8") as stream:
        stream.write("\n// Changed after review.\n")
    with pytest.raises(PermissionError):
        execute(review, digest)


@pytest.mark.skipif(shutil.which("cargo") is None, reason="Cargo is unavailable")
def test_bad_signature_blocks_and_evidence_is_rechecked(tmp_path, project):
    from backend.app.dashboard import history

    cases = json.loads((project / "cases.json").read_bytes())
    cases[0]["args"] = [42]
    path = tmp_path / "wrong_type.json"
    path.write_text(json.dumps(cases), encoding="utf-8")
    review = tmp_path / "runs" / "cargo" / "test"
    digest = prepare(project, path, review)["digest"]
    result = execute(review, digest)
    assert {r["status"] for r in result["results"]} == {"blocked"}
    attempt = Path(result["attempt"])
    report = (attempt / "report.html").read_text(encoding="utf-8")
    assert (
        "Cargo test" in report and "Chromium" not in report and "Pytest" not in report
    )
    assert history(tmp_path / "runs")[0]["status"] == "Blocked"
    with pytest.raises(FileExistsError):
        execute(review, digest)
    (attempt / "cargo.log").write_text("edited", encoding="utf-8")
    assert history(tmp_path / "runs")[0]["status"] == "Unverified"


def test_modified_snapshot_never_launches_cargo(tmp_path, project, monkeypatch):
    from backend.app import cargo_runner

    monkeypatch.setattr(
        cargo_runner, "_cargo", lambda _: pytest.fail("unexpected execution")
    )
    review = tmp_path / "review"
    digest = prepare(project, project / "cases.json", review)["digest"]
    (review / "src/lib.rs").write_text("// tampered", encoding="utf-8")
    with pytest.raises(PermissionError):
        execute(review, digest)
    assert not (review / "attempt-1").exists()


def test_build_scripts_rejected(tmp_path):
    repo = shutil.copytree(DEMO, tmp_path / "with-build")
    (repo / "build.rs").write_text("fn main() {}", encoding="utf-8")
    with pytest.raises(ValueError, match="build scripts"):
        prepare(repo, repo / "cases.json", tmp_path / "review")
