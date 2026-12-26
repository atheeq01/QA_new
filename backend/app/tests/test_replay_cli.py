"""Restart the CLI between every decision against a disposable mocked frontend."""

import json
import subprocess
import sys
from pathlib import Path

from backend.app.runner import verify_evidence
from validation.tauri.fixture import serve_journey


def test_replay_after_restart(tmp_path):
    def cli(*args, offline=False):
        code = """
from pathlib import Path
import sys
import backend.app.main as main
main.ROOT = Path(sys.argv.pop(1))
if sys.argv.pop(1) == "offline":
    from unittest.mock import Mock
    import backend.app.ai.orchestrator as workflow
    workflow.web.act = Mock(side_effect=AssertionError)
    workflow.propose = Mock(side_effect=AssertionError)
raise SystemExit(main.main())
"""
        process = subprocess.run(
            [
                sys.executable,
                "-c",
                code,
                str(tmp_path),
                "offline" if offline else "online",
                *args,
            ],
            cwd=Path(__file__).resolve().parents[3],
            capture_output=True,
            text=True,
            timeout=90,
            check=False,
        )
        assert process.returncode == 0, (process.stdout, process.stderr)
        return json.loads(process.stdout)

    with serve_journey() as target:
        request = {
            "target": target,
            "repo": str(tmp_path),
            "role": "tester",
            "runtime": "tauri-mock",
            "build_id": "demo-v1",
            "instructions": "Check synthetic greeting only.",
            "criteria": {"G": "Greet Maya"},
            "non_destructive_buttons": ["Greet"],
            "scenarios": [
                {
                    "id": "GOOD",
                    "requirement": "G",
                    "data": {"Name": "Maya"},
                    "button": "Greet",
                    "expected_command": "greet",
                    "expected": "Hello Maya",
                }
            ],
        }
        path = tmp_path / "request.json"
        path.write_text(json.dumps(request), encoding="utf-8")
        first = cli("start", str(path))
        thread = first["thread_id"]
        review = first["pending"]
        # Simulated decisions apply only to the in-process fixture above.
        original = cli(
            "resume", thread, review["ticket"], "approve", "--digest", review["digest"]
        )
        old = Path(original["attempt"])
        before = {p: p.read_bytes() for p in old.rglob("*") if p.is_file()}
        pending = cli("replay", thread, offline=True)
        assert pending == cli("show", thread, offline=True)
        permission = pending["pending"]
        assert permission["ticket"] != review["ticket"]
        assert permission["digest"] == review["digest"]
        assert permission["previous_attempt"] == str(old)
        assert permission["attempt_number"] == 2
        repeated = cli(
            "resume",
            thread,
            permission["ticket"],
            "execute",
            "--digest",
            permission["digest"],
            offline=True,
        )

    assert repeated["usage"]["model_calls"] == 0
    assert repeated["usage"]["exploration_actions"] == 1
    assert repeated["results"] == original["results"]
    assert len(repeated["attempts"]) == 2
    assert before == {p: p.read_bytes() for p in old.rglob("*") if p.is_file()}
    new = Path(repeated["attempt"])
    assert new == old.parent / "attempt-2"
    assert verify_evidence(new) == repeated["results"]
    assert "Attempt 2" in (new / "report.html").read_text(encoding="utf-8")
    script = "approved/test_generated.py"
    assert (new / script).read_bytes() == (old / script).read_bytes()
