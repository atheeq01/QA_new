import json
import shutil
from pathlib import Path
from unittest.mock import Mock

import pytest

from backend.app import cargo_lock
from backend.app._ipc import check_ipc
from backend.app.cargo_runner import execute, prepare
from backend.app.ipc_compare import _difference
from backend.app.schemas.intake import Scenario

DEMO = Path(__file__).resolve().parents[3] / "validation/rust_ipc_demo"
CONTRACT = {"payload": {"name": "string"}, "result": "string", "rust_args": ["name"]}
CASE = {"expected_command": "greet", "ipc_contract": CONTRACT}


def test_locked_rust_demo(tmp_path):
    review = tmp_path / "snapshot"
    digest = prepare(DEMO, DEMO / "cases.json", review)["digest"]
    if not shutil.which("cargo"):
        pytest.skip("Cargo is unavailable")
    result = execute(review, digest)
    log = (Path(result["attempt"]) / "cargo.log").read_text()
    if "Missing offline cache entry" in log:
        pytest.skip("Rust demo dependencies are not cached")
    assert [row["status"] for row in result["results"]] == ["passed"], log
    assert (review / "Cargo.lock").read_bytes() == (DEMO / "Cargo.lock").read_bytes()


def test_no_implicit_downloads(tmp_path, monkeypatch):
    monkeypatch.setenv("CARGO_HOME", str(tmp_path / "empty"))
    review = tmp_path / "snapshot"
    digest = prepare(DEMO, DEMO / "cases.json", review)["digest"]
    result = execute(review, digest)
    assert result["results"][0]["status"] == "blocked"
    assert (
        "Missing offline cache entry"
        in (Path(result["attempt"]) / "cargo.log").read_text()
    )


def test_lock_is_part_of_review(tmp_path):
    review = tmp_path / "snapshot"
    digest = prepare(DEMO, DEMO / "cases.json", review)["digest"]
    with (review / "Cargo.lock").open("ab") as f:
        f.write(b"# changed\n")
    with pytest.raises(PermissionError):
        execute(review, digest)
    assert not (review / "attempt-1").exists()


@pytest.mark.parametrize(
    "spec",
    [
        {"path": "../lib"},
        {"git": "https://example.invalid/repo"},
        {"registry": "other", "version": "1"},
    ],
)
def test_alternative_sources_rejected(spec):
    with pytest.raises(ValueError):
        cargo_lock.declarations({"foo": spec})


@pytest.mark.parametrize(
    "bad",
    [
        {"shape": {"name": "boolean"}},
        {"resultShape": "number"},
        {"shape": {"extra": "string", "name": "string"}},
    ],
)
def test_contract_rejects_changed_shape(bad):
    page = Mock()
    call = {"command": "greet", "shape": {"name": "string"}, "resultShape": "string"}
    page.evaluate.return_value = {
        "version": "2.13.0",
        "blocked": False,
        "calls": [call, {**call, **bad}],
    }
    record = {"ipc_before_click": 1}
    with pytest.raises(RuntimeError, match="shape"):
        check_ipc(page, record, final=True, case=CASE)
    assert record["status"] == "blocked"


def test_rust_argument_order_and_types():
    rust = json.loads((DEMO / "cases.json").read_bytes())[0]
    assert not _difference(CASE, rust)
    for changes in ({"args": [True]}, {"expected": False}, {"command": "other"}):
        assert _difference(CASE, {**rust, **changes})
    for change in (
        {"result": "text"},
        {"rust_args": ["other"]},
        {"payload": {"name": 123}},
    ):
        with pytest.raises(ValueError):
            Scenario(
                id="GOOD",
                requirement="G",
                data={},
                button="Greet",
                expected="Hi",
                expected_command="greet",
                ipc_contract={**CONTRACT, **change},
            )
