"""SQLite-persisted LangGraph QA chat flow and shared service for CLI and FastAPI UI."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, TypedDict

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph

from ..adapters.playwright_web import PlaywrightWebAdapter
from ..adapters.selenium_web import SeleniumWebAdapter
from ..adapters.tauri import TauriAdapter
from ..adapters.wpf import WpfAdapter
from ..cases import (
    CaseResult,
    ControlInfo,
    TestCase,
    require_test_database,
    suite_digest,
    validate_suite,
)
from ..doc_hub import (
    add_document,
    delete_document,
    export_cases_csv,
    list_documents,
    list_stories,
)
from ..erp_report import generate_report
from .erp_draft import detect_ai_providers, draft_cases, explain_failure, get_git_diff

ROOT = Path(__file__).resolve().parents[3]
DEFAULT_DB = ROOT / "data" / "sessions" / "erp_qa.sqlite"
REPORTS_DIR = ROOT / "runs" / "erp"

_APPROVAL_WORDS = {"ok", "okay", "yes", "yep", "sure", "approve", "approved", "go", "run it", "lgtm"}


class ChatState(TypedDict, total=False):
    session_id: str
    phase: str
    app: str
    engine: str
    target_url: str
    ai_provider: str
    requirement_file: str
    requirement_text: str
    compare_changes: str
    git_diff: str
    test_db: str
    log_paths: list[str]
    build_mode: str
    messages: list[dict]
    controls: list[dict]
    questions: list[str]
    answers: dict[str, str]
    coverage_notes: list[dict]
    cases: list[dict]
    approved_digest: str
    results: list[dict]
    report_path: str


def _review_digest(state: ChatState, cases: list[TestCase]) -> str:
    case_digest = suite_digest(cases)
    if state.get("build_mode") != "live":
        return case_digest
    scope = {
        "cases": case_digest,
        "app": state.get("app", "wpf"),
        "engine": state.get("engine", "auto"),
        "target": state.get("target_url", ""),
        "test_database": state.get("test_db", ""),
        "log_paths": state.get("log_paths", []),
        "build_mode": "live",
    }
    return hashlib.sha256(json.dumps(scope, sort_keys=True).encode("utf-8")).hexdigest()


def _build_chat_graph(checkpointer: SqliteSaver):
    """Build the QA chat LangGraph with explicit states."""
    graph = StateGraph(ChatState)

    def read_screen(state: ChatState) -> dict:
        return {"phase": "ask" if state.get("questions") else "draft"}

    def ask(state: ChatState) -> dict:
        return {"phase": "ask"}

    def draft(state: ChatState) -> dict:
        return {"phase": "wait_for_approval"}

    def wait_for_approval(state: ChatState) -> dict:
        return {"phase": "wait_for_approval"}

    def run_node(state: ChatState) -> dict:
        return {"phase": "report"}

    def report_node(state: ChatState) -> dict:
        return {"phase": "complete"}

    graph.add_node("read_screen", read_screen)
    graph.add_node("ask", ask)
    graph.add_node("draft", draft)
    graph.add_node("wait_for_approval", wait_for_approval)
    graph.add_node("run", run_node)
    graph.add_node("report", report_node)

    graph.add_edge(START, "read_screen")
    graph.add_conditional_edges(
        "read_screen",
        lambda s: "ask" if s.get("questions") else "draft",
        {"ask": "ask", "draft": "draft"},
    )
    graph.add_edge("ask", END)
    graph.add_edge("draft", "wait_for_approval")
    graph.add_edge("wait_for_approval", END)
    graph.add_edge("run", "report")
    graph.add_edge("report", END)
    return graph.compile(checkpointer=checkpointer)


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class ErpQaService:
    """Thread-safe SQLite-backed service shared by CLI and FastAPI UI."""

    def __init__(
        self,
        db_path: Path | None = None,
        reports_dir: Path | None = None,
        wpf_adapter: WpfAdapter | None = None,
        tauri_adapter: TauriAdapter | None = None,
        playwright_adapter: PlaywrightWebAdapter | None = None,
        selenium_adapter: SeleniumWebAdapter | None = None,
    ) -> None:
        self.db_path = db_path or DEFAULT_DB
        self.reports_dir = reports_dir or REPORTS_DIR
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.reports_dir.mkdir(parents=True, exist_ok=True)
        self._wpf_override = wpf_adapter
        self._tauri_override = tauri_adapter
        self._playwright_override = playwright_adapter
        self._selenium_override = selenium_adapter

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, check_same_thread=False)
        conn.execute(
            """CREATE TABLE IF NOT EXISTS erp_sessions (
                session_id TEXT PRIMARY KEY,
                state_json TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )"""
        )
        return conn

    def _load(self, session_id: str) -> ChatState:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT state_json FROM erp_sessions WHERE session_id = ?",
                (session_id,),
            ).fetchone()
        if row:
            return json.loads(row[0])
        return {
            "session_id": session_id,
            "phase": "idle",
            "app": "wpf",
            "engine": "auto",
            "target_url": "",
            "ai_provider": "auto",
            "requirement_file": "requirements/customer.md",
            "requirement_text": "",
            "compare_changes": "HEAD~1 to HEAD",
            "git_diff": "",
            "test_db": "ERP_Test",
            "log_paths": [],
            "build_mode": "buggy",
            "messages": [],
            "controls": [],
            "questions": [],
            "answers": {},
            "coverage_notes": [],
            "cases": [],
            "approved_digest": "",
            "results": [],
            "report_path": "",
        }

    def _save(self, session_id: str, state: ChatState) -> ChatState:
        with self._connect() as conn:
            conn.execute(
                """INSERT INTO erp_sessions (session_id, state_json, updated_at)
                   VALUES (?, ?, ?)
                   ON CONFLICT(session_id) DO UPDATE SET
                     state_json = excluded.state_json,
                     updated_at = excluded.updated_at""",
                (session_id, json.dumps(state), _now()),
            )
            conn.commit()
        return state

    def _sync_langgraph(self, session_id: str, state: ChatState) -> None:
        """Checkpoint state transitions into the LangGraph SQLite saver."""
        lg_db = self.db_path.with_suffix(".langgraph.sqlite")
        with sqlite3.connect(lg_db, check_same_thread=False) as conn:
            graph = _build_chat_graph(SqliteSaver(conn))
            cfg = {"configurable": {"thread_id": session_id}}
            graph.invoke(state, cfg)

    def _adapter_for(
        self,
        app: str,
        build_mode: str = "buggy",
        *,
        engine: str = "auto",
        target_url: str = "",
    ):
        sim = build_mode if build_mode in ("clean", "buggy") else None
        if engine == "selenium":
            return self._selenium_override or SeleniumWebAdapter(target_url=target_url, simulated_mode=sim)
        if engine == "playwright" or (engine == "auto" and app == "web"):
            return self._playwright_override or PlaywrightWebAdapter(target_url=target_url, simulated_mode=sim)
        if app == "tauri":
            return self._tauri_override or TauriAdapter(
                cdp_url=target_url or "http://127.0.0.1:9222",
                simulated_mode=sim,
            )
        return self._wpf_override or WpfAdapter(simulated_mode=sim, app_target=target_url)

    def _public_view(self, state: ChatState) -> dict:
        cases = [TestCase.model_validate(c) for c in state.get("cases", [])]
        active_cases = [c for c in cases if c.status != "Rejected"]
        current_digest = _review_digest(state, cases) if active_cases else ""
        approved = bool(state.get("approved_digest") and state["approved_digest"] == current_digest)
        report_path = state.get("report_path", "")
        report_url = f"/api/reports/{state['session_id']}/report.html" if report_path else ""
        return {
            **state,
            "current_digest": current_digest,
            "is_approved": approved,
            "active_case_count": len(active_cases),
            "report_url": report_url,
            "ai_providers": detect_ai_providers(),
        }

    def get_state(self, session_id: str = "default") -> dict:
        return self._public_view(self._load(session_id))

    def reset_session(self, session_id: str = "default") -> dict:
        with self._connect() as conn:
            conn.execute("DELETE FROM erp_sessions WHERE session_id = ?", (session_id,))
            conn.commit()
        return self.get_state(session_id)

    def _read_req_text(self, requirement_file: str) -> str:
        path = Path(requirement_file)
        if not path.is_absolute():
            path = ROOT / requirement_file
        if path.is_file():
            return path.read_text(encoding="utf-8", errors="replace")
        return ""

    def upload_document(self, kind: str, name: str, data: bytes) -> dict:
        return add_document(self.db_path, kind, name, data)

    def list_docs_state(self) -> dict:
        return {
            "docs": list_documents(self.db_path),
            "stories": list_stories(self.db_path),
            "ai_providers": detect_ai_providers(),
        }

    def delete_document(self, doc_id: int) -> None:
        delete_document(self.db_path, doc_id)

    def export_approved_csv(self, session_id: str = "default") -> str:
        state = self._load(session_id)
        cases = [TestCase.model_validate(c) for c in state.get("cases", []) if c.get("status") != "Rejected"]
        results = [CaseResult.model_validate(r) for r in state.get("results", [])]
        return export_cases_csv(cases, results)

    def start_new_run(
        self,
        session_id: str = "default",
        *,
        app: Literal["wpf", "tauri", "web"] = "wpf",
        engine: Literal["auto", "flaui", "playwright", "selenium"] = "auto",
        target_url: str = "",
        ai_provider: Literal["auto", "gemini", "claude", "offline"] = "auto",
        requirement_file: str = "requirements/customer.md",
        compare_changes: str = "HEAD~1 to HEAD",
        test_db: str = "ERP_Test",
        log_paths: list[str] | None = None,
        build_mode: str = "buggy",
    ) -> dict:
        db = require_test_database(test_db)
        if build_mode == "live":
            target_url = target_url.strip()
            if not target_url and engine not in ("playwright", "selenium"):
                if app == "tauri":
                    target_url = "http://127.0.0.1:9222"
                elif app == "wpf":
                    target_url = os.getenv("QA_WPF_APP", "").strip()
            if not target_url:
                raise ValueError("Set a target before drafting cases for a live run.")
        req_text = self._read_req_text(requirement_file)
        diff = get_git_diff(ROOT, compare_changes)
        adapter = self._adapter_for(app, build_mode, engine=engine, target_url=target_url)
        controls = adapter.inspect()

        state = self._load(session_id)
        draft = draft_cases(
            req_text,
            controls,
            app=app,
            engine=engine,
            git_diff=diff,
            answers=state.get("answers", {}),
            provider=ai_provider,
        )

        messages = list(state.get("messages", []))
        if not messages:
            messages.append(
                {
                    "role": "user",
                    "text": f"Story: {requirement_file}. Check this screen.",
                }
            )
        messages.append(
            {
                "role": "agent",
                "text": f"I read the screen ({app.upper()}).",
                "controls": [c.model_dump() for c in controls],
            }
        )
        if draft.questions:
            messages.append({"role": "agent", "text": f"I have one doubt. {draft.questions[0]}"})
        messages.append(
            {
                "role": "agent",
                "text": f"I drafted {len(draft.cases)} test cases. Check them before I run anything.",
            }
        )

        state.update(
            app=app,
            engine=engine,
            target_url=target_url,
            ai_provider=ai_provider,
            requirement_file=requirement_file,
            requirement_text=req_text,
            compare_changes=compare_changes,
            git_diff=diff,
            test_db=db,
            log_paths=log_paths or [],
            build_mode=build_mode,
            controls=[c.model_dump() for c in controls],
            questions=draft.questions,
            coverage_notes=draft.coverage_notes,
            cases=[c.model_dump() for c in draft.cases],
            approved_digest="",
            messages=messages,
            phase="wait_for_approval",
        )
        self._sync_langgraph(session_id, state)
        self._save(session_id, state)
        return self._public_view(state)

    def send_chat_message(self, session_id: str, text: str) -> dict:
        cleaned = (text or "").strip()
        if not cleaned:
            raise ValueError("Message cannot be empty.")

        state = self._load(session_id)
        messages = list(state.get("messages", []))
        messages.append({"role": "user", "text": cleaned})
        lower = cleaned.lower().strip(" .!")

        # CRITICAL SAFETY RULE: chat text can never approve test cases.
        if lower in _APPROVAL_WORDS or lower.startswith("approve"):
            messages.append(
                {
                    "role": "agent",
                    "text": "Chat messages cannot approve test cases. Open Review cases and click Approve on the exact cases shown.",
                }
            )
            state["messages"] = messages
            self._save(session_id, state)
            return self._public_view(state)

        if "check screen" in lower:
            app = state.get("app", "wpf")
            engine = state.get("engine", "auto")
            adapter = self._adapter_for(
                app, state.get("build_mode", "live"), engine=engine, target_url=state.get("target_url", "")
            )
            controls = adapter.inspect()
            req_text = state.get("requirement_text") or self._read_req_text(
                state.get("requirement_file", "requirements/customer.md")
            )
            if len(cleaned) > 25 and "story:" in lower:
                req_text = cleaned
            draft = draft_cases(
                req_text,
                controls,
                app=app,
                engine=engine,
                git_diff=state.get("git_diff", ""),
                answers=state.get("answers", {}),
                provider=state.get("ai_provider", "auto"),
            )
            messages.append(
                {
                    "role": "agent",
                    "text": "I read the screen.",
                    "controls": [c.model_dump() for c in controls],
                }
            )
            if draft.questions:
                messages.append({"role": "agent", "text": f"I have one doubt. {draft.questions[0]}"})
            else:
                messages.append(
                    {
                        "role": "agent",
                        "text": f"I drafted {len(draft.cases)} test cases. Check them before I run anything.",
                    }
                )
            state.update(
                requirement_text=req_text,
                controls=[c.model_dump() for c in controls],
                questions=draft.questions,
                coverage_notes=draft.coverage_notes,
                cases=[c.model_dump() for c in draft.cases],
                approved_digest="",
                messages=messages,
                phase="ask" if draft.questions else "wait_for_approval",
            )
            self._sync_langgraph(session_id, state)
            self._save(session_id, state)
            return self._public_view(state)

        if state.get("questions"):
            answers = dict(state.get("answers", {}))
            question = state["questions"][0]
            answers["duplicate_phone" if "duplicate" in question.lower() else question] = cleaned
            controls = [ControlInfo.model_validate(c) for c in state.get("controls", [])]
            app = state.get("app", "wpf")
            draft = draft_cases(
                state.get("requirement_text", ""),
                controls,
                app=app,
                engine=state.get("engine", "auto"),
                git_diff=state.get("git_diff", ""),
                answers=answers,
                provider=state.get("ai_provider", "auto"),
            )
            messages.append(
                {
                    "role": "agent",
                    "text": f"I drafted {len(draft.cases)} test cases. Check them before I run anything.",
                }
            )
            state.update(
                answers=answers,
                questions=draft.questions,
                cases=[c.model_dump() for c in draft.cases],
                coverage_notes=draft.coverage_notes,
                approved_digest="",
                messages=messages,
                phase="wait_for_approval",
            )
            self._sync_langgraph(session_id, state)
            self._save(session_id, state)
            return self._public_view(state)

        if "draft" in lower:
            controls = [ControlInfo.model_validate(c) for c in state.get("controls", [])]
            if not controls:
                controls = self._adapter_for(state.get("app", "wpf"), state.get("build_mode", "buggy")).inspect()
            app = state.get("app", "wpf")
            draft = draft_cases(
                state.get("requirement_text", ""),
                controls,
                app=app,
                engine=state.get("engine", "auto"),
                git_diff=state.get("git_diff", ""),
                answers=state.get("answers", {}),
                provider=state.get("ai_provider", "auto"),
            )
            messages.append(
                {
                    "role": "agent",
                    "text": f"I drafted {len(draft.cases)} test cases. Check them before I run anything.",
                }
            )
            state.update(
                controls=[c.model_dump() for c in controls],
                cases=[c.model_dump() for c in draft.cases],
                approved_digest="",
                messages=messages,
                phase="wait_for_approval",
            )
            self._save(session_id, state)
            return self._public_view(state)

        if lower == "run":
            messages.append(
                {
                    "role": "agent",
                    "text": "Review the cases and click Approve, then use Run approved cases.",
                }
            )
        elif lower == "report":
            msg = (
                f"Report is ready at /api/reports/{session_id}/report.html"
                if state.get("report_path")
                else "No run results yet. Approve and run cases first."
            )
            messages.append({"role": "agent", "text": msg})
        else:
            messages.append(
                {
                    "role": "agent",
                    "text": "Type 'check screen' to inspect controls, 'draft cases' to regenerate cases, or 'report' to open the latest report.",
                }
            )

        state["messages"] = messages
        self._save(session_id, state)
        return self._public_view(state)

    def edit_case(self, session_id: str, case_id: str, patch: dict[str, Any]) -> dict:
        state = self._load(session_id)
        updated: list[TestCase] = []
        found = False
        for raw in state.get("cases", []):
            case = TestCase.model_validate(raw)
            if case.id == case_id:
                merged = {**case.model_dump(), **patch, "status": "Edited"}
                case = TestCase.model_validate(merged)
                found = True
            updated.append(case)
        if not found:
            raise ValueError(f"Case not found: {case_id}")
        validate_suite(updated)
        state["cases"] = [c.model_dump() for c in updated]
        # Any edit invalidates prior approval.
        state["approved_digest"] = ""
        state["phase"] = "wait_for_approval"
        self._save(session_id, state)
        return self._public_view(state)

    def reject_case(self, session_id: str, case_id: str) -> dict:
        state = self._load(session_id)
        updated: list[dict] = []
        found = False
        for raw in state.get("cases", []):
            case = TestCase.model_validate(raw)
            if case.id == case_id:
                case = case.model_copy(update={"status": "Rejected"})
                found = True
            updated.append(case.model_dump())
        if not found:
            raise ValueError(f"Case not found: {case_id}")
        state["cases"] = updated
        state["approved_digest"] = ""
        self._save(session_id, state)
        return self._public_view(state)

    def approve_cases(
        self, session_id: str, digest: str, *, confirm_test_database: bool = False
    ) -> dict:
        state = self._load(session_id)
        cases = [TestCase.model_validate(c) for c in state.get("cases", [])]
        active = [c for c in cases if c.status != "Rejected"]
        if not active:
            raise ValueError("No active test cases to approve.")
        expected = _review_digest(state, cases)
        if not digest or digest != expected:
            raise ValueError("Approval digest does not match the current review. Review again.")
        if state.get("build_mode") == "live":
            if not state.get("target_url"):
                raise ValueError("Start a new run with a target before approving live cases.")
            if confirm_test_database is not True:
                raise ValueError("Confirm that the reviewed target uses the displayed test database.")
        approved_cases = [
            c.model_copy(update={"status": "Approved"}) if c.status != "Rejected" else c
            for c in cases
        ]
        state["cases"] = [c.model_dump() for c in approved_cases]
        state["approved_digest"] = expected
        state["phase"] = "approved"
        self._save(session_id, state)
        return self._public_view(state)

    def run_approved(
        self,
        session_id: str = "default",
        *,
        build_mode: str | None = None,
        engine: str | None = None,
        target_url: str | None = None,
        test_db: str | None = None,
        log_paths: list[str] | None = None,
    ) -> dict:
        state = self._load(session_id)
        reviewed_mode = state.get("build_mode", "buggy")
        build_mode = build_mode or reviewed_mode
        reviewed_db = state.get("test_db", "")
        db = require_test_database(test_db if test_db is not None else reviewed_db)
        cases = [TestCase.model_validate(c) for c in state.get("cases", [])]
        active = [c for c in cases if c.status != "Rejected"]
        if not active:
            raise ValueError("No approved test cases to run.")
        current_digest = _review_digest(state, cases)
        if not state.get("approved_digest") or state["approved_digest"] != current_digest:
            raise PermissionError("Cases must be explicitly approved before running.")

        app = state.get("app", "wpf")
        reviewed_engine = state.get("engine", "auto")
        reviewed_target = state.get("target_url", "")
        reviewed_logs = state.get("log_paths", [])
        eff_engine = engine or reviewed_engine
        eff_target = target_url if target_url is not None else reviewed_target
        logs = log_paths if log_paths is not None else reviewed_logs
        if "live" in (build_mode, reviewed_mode) and (
            build_mode != reviewed_mode or eff_engine != reviewed_engine
            or eff_target != reviewed_target or db != reviewed_db or logs != reviewed_logs
        ):
            raise PermissionError("Live runs must use the reviewed target, engine, database and logs. Start a new review to change them.")
        adapter = self._adapter_for(app, build_mode, engine=eff_engine, target_url=eff_target)
        out_dir = self.reports_dir / session_id
        out_dir.mkdir(parents=True, exist_ok=True)

        results: list[CaseResult] = []
        for case in active:
            res = adapter.run_case(case, db, out_dir, log_paths=logs)
            if res.status == "FAIL" and not res.possible_cause:
                explanation = explain_failure(
                    case,
                    res,
                    provider=state.get("ai_provider", "auto"),  # type: ignore[arg-type]
                )
                res = res.model_copy(update={"possible_cause": explanation["possible_cause"]})
            results.append(res)
        report_file = generate_report(
            {"app": app, "test_db": db, "build_mode": build_mode},
            active,
            results,
            out_dir / "report.html",
        )

        state.update(
            test_db=db,
            build_mode=build_mode,
            results=[r.model_dump() for r in results],
            report_path=str(report_file),
            phase="complete",
        )
        self._save(session_id, state)
        return self._public_view(state)

    def triage_result(
        self,
        session_id: str,
        case_id: str,
        decision: Literal["app_bug", "expected_behaviour", "wrong_test"],
        note: str = "",
    ) -> dict:
        state = self._load(session_id)
        updated: list[CaseResult] = []
        found = False
        for raw in state.get("results", []):
            res = CaseResult.model_validate(raw)
            if res.case_id == case_id:
                res = res.model_copy(update={"triage_decision": decision, "triage_note": note})
                found = True
            updated.append(res)
        if not found:
            raise ValueError(f"Result not found for case: {case_id}")

        cases = [TestCase.model_validate(c) for c in state.get("cases", []) if c.get("status") != "Rejected"]
        out_dir = self.reports_dir / session_id
        report_file = generate_report(
            {
                "app": state.get("app", "wpf"),
                "test_db": state.get("test_db", "ERP_Test"),
                "build_mode": state.get("build_mode", "buggy"),
            },
            cases,
            updated,
            out_dir / "report.html",
        )
        state["results"] = [r.model_dump() for r in updated]
        state["report_path"] = str(report_file)
        self._save(session_id, state)
        return self._public_view(state)
