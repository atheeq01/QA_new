"""Integration with Tauri's real IPC dispatcher and a synthetic MockRuntime app."""

import hashlib
import os
from pathlib import Path

import pytest

from backend.app import cargo_lock
from backend.app.cargo_runner import execute, mock_runtime, prepare, verify_cargo
from backend.app.dashboard import history

DEMO = Path(__file__).resolve().parents[3] / "validation/tauri_runtime"


def test_review_includes_runtime_and_locked_source(tmp_path):
    review = tmp_path / "review"
    prepared = prepare(DEMO, DEMO / "cases.json", review)
    assert mock_runtime((review / "Cargo.toml").read_bytes())
    assert (
        prepared["files"]["Cargo.lock"]
        == hashlib.sha256((DEMO / "Cargo.lock").read_bytes()).hexdigest()
    )
    assert not (review / "attempt-1").exists()


@pytest.mark.skipif(
    os.getenv("QA_TEST_TAURI_RUNTIME") != "1",
    reason="Enable with QA_TEST_TAURI_RUNTIME=1 and provision the Tauri toolchain",
)
def test_tauri_command_dispatch(tmp_path):
    review = tmp_path / "runs/cargo/test"
    prepared = prepare(DEMO, DEMO / "cases.json", review)
    result = execute(review, prepared["digest"])
    attempt = Path(result["attempt"])
    assert result["results"] == verify_cargo(attempt)
    assert {row["id"]: row["status"] for row in result["results"]} == {
        name: "passed"
        for name in (
            "GOOD",
            "unknown_command",
            "missing_argument",
            "wrong_type",
            "event_roundtrip",
        )
    }, (attempt / "cargo.log").read_text(encoding="utf-8", errors="replace")[-2200:]
    assert "Tauri MockRuntime" in (attempt / "report.html").read_text(encoding="utf-8")
    assert history(tmp_path / "runs")[0]["group"] == "Cargo · Tauri MockRuntime"


def test_missing_foreign_archive_and_corrupt_cache(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    monkeypatch.setenv("CARGO_HOME", str(cache))
    files = {
        "Cargo.toml": b'[package]\nname="demo"\nversion="0.1.0"\n',
        "Cargo.lock": f'''version = 4
[[package]]
name = "demo"
version = "0.1.0"
[[package]]
name = "windows"
version = "1.0.0"
source = "{cargo_lock.REGISTRY}"
checksum = "{"0" * 64}"
'''.encode(),
    }
    index = cache / "registry/index" / cargo_lock.CACHE / ".cache/wi/nd/windows"
    index.parent.mkdir(parents=True)
    index.write_bytes(b"metadata")
    cargo_lock.stage(files, tmp_path / "staged")
    archive = cache / "registry/cache" / cargo_lock.CACHE / "windows-1.0.0.crate"
    archive.parent.mkdir(parents=True)
    archive.write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="Checksum mismatch"):
        cargo_lock.stage(files, tmp_path / "corrupt")
