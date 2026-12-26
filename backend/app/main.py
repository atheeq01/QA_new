"""Run from the project root with python -m backend.app.main."""

import argparse
import json
import os
import sqlite3
import sys
from collections import Counter
from pathlib import Path
from uuid import UUID, uuid4

# Disable implicit LangSmith uploads even when the parent shell enables tracing.
os.environ["LANGSMITH_TRACING"] = "false"
os.environ["LANGCHAIN_TRACING_V2"] = "false"
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command

from .ai.budget import Limits, Usage
from .ai.orchestrator import signature, workflow
from .schemas.intake import Request

ROOT = Path(__file__).resolve().parents[2]


def session(
    home, thread, request=None, response=None, driver=None, limits=None, *, replay=False
):
    if replay and (request is not None or response is not None or limits is not None):
        raise ValueError("Replay cannot change the request, decision or limits")
    thread = str(UUID(thread))
    database = home / "data/sessions"
    database.mkdir(parents=True, exist_ok=True)
    db = database / f"{thread}.sqlite"
    if request is None and not db.is_file():
        raise ValueError("Unknown session")
    connection = sqlite3.connect(db, check_same_thread=False)
    try:
        run = home / "runs" / thread
        graph = workflow(
            SqliteSaver(connection), run, **({"driver": driver} if driver else {})
        )
        cfg = {"configurable": {"thread_id": thread}}
        state = graph.get_state(cfg)
        if request is not None:
            if state.values:
                raise ValueError("Session already exists")
            graph.invoke(
                {
                    "request": request.model_dump(mode="json"),
                    "limits": (limits or Limits.defaults()).model_dump(),
                    "usage": Usage().model_dump(),
                    "revision": 0,
                    "phase": "intake",
                },
                cfg,
            )
        elif not state.values:
            raise ValueError("Unknown session")
        elif replay:
            previous = state.values
            if (
                previous.get("phase") != "complete"
                or state.next
                or state.interrupts
                or not previous.get("attempt")
                or previous.get("approval") != signature(previous)
            ):
                raise ValueError("Replay requires a completed, approved session")
            number = previous.get("attempt_number", 1) + 1
            # Older completed checkpoints predate the attempt history.
            attempts = previous.get("attempts") or [
                {
                    "attempt": previous["attempt"],
                    "counts": dict(Counter(r["status"] for r in previous["results"])),
                }
            ]
            # Enter the permission node with the saved scope and counters. A replay
            # request alone must never launch a browser or regenerate the suite.
            graph.invoke(
                {
                    "phase": "permission",
                    "reason": (
                        f"Repeat the approved actions in attempt {number}? "
                        "They may repeat side effects. Inspect the previous attempt first."
                    ),
                    "attempt_number": number,
                    "attempts": attempts,
                    "previous_attempt": previous["attempt"],
                    "attempt": "",
                    "results": [],
                },
                cfg,
            )
        elif response is not None:
            pending = state.interrupts
            if (
                len(pending) != 1
                or response.get("ticket") != f"{thread}.{pending[0].id}"
            ):
                raise ValueError("Stale or mismatched decision")
            question = pending[0].value
            valid = {
                "paused": {"extend", "reject"},
                "review": {"approve", "revise", "reject"},
                "clarify": {"answer", "reject"},
                "permission": {"execute", "reject"},
            }
            if response.get("action") not in valid[question["kind"]]:
                raise ValueError("Invalid decision")
            if (
                response["action"] in ("approve", "execute")
                and response.get("digest") != question["digest"]
            ):
                raise ValueError("Wrong review digest")
            if response["action"] in {"revise", "answer", "extend"}:
                delta = response.get("changes")
                if not isinstance(delta, dict) or not delta:
                    raise ValueError("Provide a JSON object of changes")
                if response["action"] == "extend":
                    old = state.values["limits"]
                    Limits(**{**old, **delta})
                    if any(value <= old[key] for key, value in delta.items()):
                        raise ValueError(
                            "An extension must increase each specified limit"
                        )
                else:
                    if not set(delta) <= {"role", "criteria", "scenarios"}:
                        raise ValueError("Only role, criteria and scenarios may change")
                    Request.model_validate({**state.values["request"], **delta})
            graph.invoke(Command(resume=response), cfg)
        state = graph.get_state(cfg)
        result = {
            k: v
            for k, v in state.values.items()
            if k
            in (
                "phase",
                "reason",
                "revision",
                "usage",
                "gaps",
                "attempt",
                "attempts",
                "results",
            )
        }
        result["thread_id"] = thread
        if state.interrupts:
            q = state.interrupts[0]
            result["pending"] = {**q.value, "ticket": f"{thread}.{q.id}"}
        return result
    finally:
        connection.close()


def main():
    parser = argparse.ArgumentParser(
        description="Explore, review and run a scoped web QA session"
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("start").add_argument("input", type=Path)
    sub.add_parser("show").add_argument("thread")
    sub.add_parser(
        "replay", help="Request a fresh execution decision for a completed session"
    ).add_argument("thread")
    resume = sub.add_parser("resume")
    resume.add_argument("thread")
    resume.add_argument("ticket")
    resume.add_argument(
        "action", choices=["answer", "approve", "reject", "revise", "execute", "extend"]
    )
    resume.add_argument("--digest")
    resume.add_argument("--changes", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "start":
            result = session(
                ROOT, str(uuid4()), Request.model_validate_json(args.input.read_bytes())
            )
        elif args.command == "replay":
            result = session(ROOT, args.thread, replay=True)
        elif args.command == "show":
            result = session(ROOT, args.thread)
        else:
            changes = json.loads(args.changes.read_bytes()) if args.changes else {}
            result = session(
                ROOT,
                args.thread,
                response={
                    "ticket": args.ticket,
                    "action": args.action,
                    "digest": args.digest,
                    "changes": changes,
                },
            )
        print(json.dumps(result, indent=2))
        if result["phase"] in {"blocked", "paused", "rejected"} or any(
            row["status"] != "passed" for row in result.get("results", [])
        ):
            return 1
    except (ValueError, OSError, sqlite3.Error) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
