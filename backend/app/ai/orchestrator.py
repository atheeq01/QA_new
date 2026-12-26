"""One persisted graph. Interrupt nodes never launch browsers or spend tokens."""

import json
from collections import Counter
from pathlib import Path
from time import monotonic
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from pydantic import ValidationError

from ..adapters import web
from ..schemas.intake import Request
from .budget import LimitReached, Limits, Usage
from .context import collect
from .design import design, digest, propose


class State(TypedDict, total=False):
    request: dict
    observations: dict
    limits: dict
    usage: dict
    revision: int
    suite: list
    gaps: list
    reason: str
    phase: str
    approval: str
    attempts: list
    attempt_number: int
    previous_attempt: str
    attempt: str
    results: list
    resume_phase: str
    sources: list


def signature(s):
    return digest(
        [s["request"], s["suite"], s["observations"]["digest"], s["revision"]]
    )


def workflow(store, root: Path, driver=web):
    graph = StateGraph(State)

    def work(name, fn):
        def step(state):
            usage = Usage(**state["usage"])
            limits = Limits(**state["limits"])
            start = monotonic()
            try:
                usage.charge(limits, graph_steps=1)
                patch = fn(state, usage, limits)
            except LimitReached as exc:
                patch = {"phase": "paused", "reason": str(exc), "resume_phase": name}
            except Exception as exc:  # noqa: BLE001 - normalize driver errors at the workflow boundary
                # Avoid copying model messages, credentials or page content into errors.
                patch = {"phase": "blocked", "reason": f"{name}: {type(exc).__name__}"}
            usage.active_seconds += monotonic() - start
            return {**patch, "usage": usage.model_dump()}

        graph.add_node(name, step)

    def intake(s, u, l):
        req = Request.model_validate(s["request"])
        if not req.role:
            return {
                "phase": "clarify",
                "reason": "Which test role should this journey use?",
            }
        return {"phase": "explore", "reason": "", "sources": collect(req)}

    def explore(s, u, l):
        req = Request.model_validate(s["request"])
        u.charge(l, exploration_actions=1)
        result = driver.act(
            "inspect",
            str(req.target),
            root / "discovery",
            runtime=req.runtime,
            build_id=req.build_id,
        )
        observed = {k: result[k] for k in ("buttons", "labels")}
        observed["selects"] = result.get("selects", [])
        observed["digest"] = digest(result["snapshot"])
        return {"observations": observed, "phase": "design"}

    def create(s, u, l):
        req = Request.model_validate(s["request"])
        try:
            if not req.scenarios and req.use_gemini:
                draft = propose(req, s["observations"], u, l)
                req = Request.model_validate({**s["request"], "scenarios": draft})
            suite = design(req, s["observations"])
            for case in suite:
                for source in s["sources"]:
                    for line in source["lines"].get(case["requirement"], []):
                        case["evidence"].append(f"candidate:{source['file']}:{line}")
        except (ValidationError, ValueError, PermissionError) as exc:
            return {
                "phase": "clarify",
                "reason": str(exc)
                if type(exc) in (PermissionError, ValueError)
                else "Supply valid scenarios",
            }
        rev = s["revision"] + 1
        gaps = sorted(set(req.criteria) - {c["requirement"] for c in suite})
        directory = root / str(rev)
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "review.json").write_text(
            json.dumps({"cases": suite, "gaps": gaps}, indent=2), encoding="utf-8"
        )
        return {
            "phase": "review",
            "revision": rev,
            "suite": suite,
            "gaps": gaps,
            "reason": "",
            "approval": "",
        }

    def decision(s):
        review = s["phase"] == "review"
        payload = {
            "kind": s["phase"],
            "question": s["reason"]
            or "Review the cases and approve, revise or reject.",
        }
        if review:
            payload.update(
                digest=signature(s),
                revision=s["revision"],
                gaps=s["gaps"],
                cases=s["suite"],
                target=s["request"]["target"],
            )
        answer = interrupt(payload)
        usage = Usage(**s["usage"])
        try:
            usage.charge(
                Limits(**s["limits"]),
                graph_steps=1,
                **(
                    {"clarifications": 1}
                    if not review
                    else {"revisions": 1}
                    if answer.get("action") == "revise"
                    else {}
                ),
            )
        except LimitReached as exc:
            return {"phase": "paused", "reason": str(exc), "resume_phase": s["phase"]}
        patch = {"usage": usage.model_dump()}
        if answer["action"] == "reject":
            return {**patch, "phase": "rejected"}
        if (
            review
            and answer["action"] == "approve"
            and answer["digest"] == signature(s)
        ):
            return {**patch, "phase": "generate", "approval": signature(s)}
        changes = answer.get("changes", {})
        if not changes or not set(changes) <= {"role", "scenarios", "criteria"}:
            raise ValueError("Provide corrections to role, criteria or scenarios")
        req = Request.model_validate({**s["request"], **changes})
        return {
            **patch,
            "request": req.model_dump(mode="json"),
            "phase": "design" if s.get("observations") and req.role else "intake",
            "approval": "",
        }

    def generate(s, u, l):
        from ..runner import generate

        if not s["approval"] or signature(s) != s["approval"]:
            raise PermissionError("Review changed")
        directory = root / str(s["revision"])
        generate(s["suite"], directory, runtime=s["request"].get("runtime", "web"))
        buttons = {
            step["label"]
            for case in s["suite"]
            for step in case["steps"]
            if step["action"] == "click"
        }
        if not buttons.issubset(s["request"]["non_destructive_buttons"]):
            return {
                "phase": "permission",
                "reason": "The suite contains actions outside the non-destructive list. Confirm execution separately.",
            }
        return {"phase": "execute"}

    def permission(s):
        confirmed = interrupt(
            {
                "kind": "permission",
                "attempt_number": s.get("attempt_number", 1),
                "previous_attempt": s.get("previous_attempt"),
                "runtime": s["request"].get("runtime", "web"),
                "question": s["reason"],
                "digest": s["approval"],
                "target": s["request"]["target"],
                "cases": s["suite"],
            }
        )
        if (
            confirmed.get("action") == "execute"
            and confirmed.get("digest") == s["approval"]
        ):
            return {"phase": "execute", "reason": ""}
        return {"phase": "rejected"}

    def execute(s, u, l):
        if s["approval"] != signature(s):
            raise PermissionError
        directory = root / str(s["revision"])
        attempt = directory / f"attempt-{s.get('attempt_number', 1)}"
        # An interrupted process might already have submitted a form.
        if attempt.exists() or attempt.is_symlink():
            return {
                "phase": "blocked",
                "reason": "Existing attempt. Inspect before any retry.",
            }
        if json.loads((directory / "cases.json").read_bytes()) != s["suite"]:
            raise PermissionError("Generated suite changed after approval")
        metadata = {
            "approved_suite": s["suite"],
            "attempt_number": s.get("attempt_number", 1),
            "requirements": list(s["request"]["criteria"]),
            "remaining_seconds": max(1, int(l.active_seconds - u.active_seconds)),
            "cost_microusd": u.cost_microusd,
            "runtime": s["request"].get("runtime", "web"),
        }
        results = driver.run_tests(
            directory, s["request"]["target"], attempt, metadata=metadata
        )
        summary = {
            "attempt": str(attempt),
            "counts": dict(Counter(row["status"] for row in results)),
        }
        return {
            "results": results,
            "attempt": str(attempt),
            "attempts": [*s.get("attempts", []), summary],
            "phase": "complete",
        }

    def extend(s):
        answer = interrupt(
            {
                "kind": "paused",
                "question": s["reason"],
                "limits": s["limits"],
                "usage": s["usage"],
            }
        )
        if answer["action"] == "reject":
            return {"phase": "rejected"}
        updated = Limits(**{**s["limits"], **answer["changes"]})
        return {
            "limits": updated.model_dump(),
            "phase": s["resume_phase"],
            "reason": "",
        }

    graph.add_node("extend", extend)
    for name, fn in (
        ("intake", intake),
        ("explore", explore),
        ("design", create),
        ("generate", generate),
        ("execute", execute),
    ):
        work(name, fn)
    graph.add_node("decision", decision)
    graph.add_node("permission", permission)
    graph.add_conditional_edges(
        START, lambda s: "permission" if s["phase"] == "permission" else "intake"
    )
    routes = {
        name: name
        for name in ("intake", "explore", "design", "generate", "permission", "execute")
    }
    routes.update(review="decision", clarify="decision", paused="extend")
    for name in set(routes.values()):
        graph.add_conditional_edges(name, lambda s: routes.get(s["phase"], END))
    return graph.compile(checkpointer=store)
