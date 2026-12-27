"""Local FastAPI server bound to 127.0.0.1 serving the ERP QA chat and review UI."""

from __future__ import annotations

import argparse
import base64
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, StrictBool

from ..ai.chat import ErpQaService

STATIC_DIR = Path(__file__).resolve().parent / "static"


class ChatMessageBody(BaseModel):
    text: str = Field(min_length=1, max_length=8000)
    session_id: str = "default"


class DraftRunBody(BaseModel):
    session_id: str = "default"
    app: Literal["wpf", "tauri", "web"] = "wpf"
    engine: Literal["auto", "flaui", "playwright", "selenium"] = "auto"
    target_url: str = ""
    ai_provider: Literal["auto", "gemini", "claude", "offline"] = "auto"
    requirement_file: str = "requirements/customer.md"
    compare_changes: str = "HEAD~1 to HEAD"
    test_db: str = "ERP_Test"
    log_paths: list[str] = Field(default_factory=list)
    build_mode: Literal["clean", "buggy", "live"] = "live"


class UploadDocBody(BaseModel):
    kind: Literal["instructions", "ba_report", "stories"]
    name: str = Field(min_length=1, max_length=200)
    content_base64: str = Field(min_length=1)


class ApproveBody(BaseModel):
    session_id: str = "default"
    digest: str = Field(min_length=1)
    confirm_test_database: StrictBool = False


class EditCaseBody(BaseModel):
    session_id: str = "default"
    patch: dict


class RejectCaseBody(BaseModel):
    session_id: str = "default"


class ExecuteRunBody(BaseModel):
    session_id: str = "default"
    build_mode: Literal["clean", "buggy", "live"] | None = None
    engine: Literal["auto", "flaui", "playwright", "selenium"] | None = None
    target_url: str | None = None
    test_db: str | None = None
    log_paths: list[str] | None = None


class TriageBody(BaseModel):
    session_id: str = "default"
    decision: Literal["app_bug", "expected_behaviour", "wrong_test"]
    note: str = ""
    run_id: str | None = None


class ResetBody(BaseModel):
    session_id: str = "default"


def create_app(service: ErpQaService | None = None) -> FastAPI:
    svc = service or ErpQaService()
    app = FastAPI(title="ERP QA", docs_url=None, redoc_url=None)
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/", response_class=HTMLResponse)
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/api/state")
    def get_state(session_id: str = Query("default")) -> dict:
        return svc.get_state(session_id)

    @app.post("/api/chat")
    def post_chat(body: ChatMessageBody) -> dict:
        try:
            return svc.send_chat_message(body.session_id, body.text)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/docs")
    def get_docs() -> dict:
        return svc.list_docs_state()

    @app.post("/api/docs/upload")
    def post_upload_doc(body: UploadDocBody) -> dict:
        try:
            raw = base64.b64decode(body.content_base64, validate=True)
            return svc.upload_document(body.kind, body.name, raw)
        except (ValueError, Exception) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.delete("/api/docs/{doc_id}")
    def delete_doc(doc_id: int) -> dict:
        svc.delete_document(doc_id)
        return {"ok": True}

    @app.get("/api/cases/export.csv")
    def export_csv(session_id: str = Query("default")) -> PlainTextResponse:
        csv_text = svc.export_approved_csv(session_id)
        return PlainTextResponse(
            content=csv_text,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="test_cases.csv"'},
        )

    @app.post("/api/runs/draft")
    def post_draft(body: DraftRunBody) -> dict:
        try:
            return svc.start_new_run(
                body.session_id,
                app=body.app,
                engine=body.engine,
                target_url=body.target_url,
                ai_provider=body.ai_provider,
                requirement_file=body.requirement_file,
                compare_changes=body.compare_changes,
                test_db=body.test_db,
                log_paths=body.log_paths,
                build_mode=body.build_mode,
            )
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/cases/{case_id}/edit")
    def post_edit(case_id: str, body: EditCaseBody) -> dict:
        try:
            return svc.edit_case(body.session_id, case_id, body.patch)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/cases/{case_id}/reject")
    def post_reject(case_id: str, body: RejectCaseBody) -> dict:
        try:
            return svc.reject_case(body.session_id, case_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/cases/approve")
    def post_approve(body: ApproveBody) -> dict:
        try:
            return svc.approve_cases(
                body.session_id, body.digest, confirm_test_database=body.confirm_test_database
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/runs/execute")
    def post_execute(body: ExecuteRunBody) -> dict:
        try:
            return svc.run_approved(
                body.session_id,
                build_mode=body.build_mode,
                engine=body.engine,
                target_url=body.target_url,
                test_db=body.test_db,
                log_paths=body.log_paths,
            )
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/results/{case_id}/triage")
    def post_triage(case_id: str, body: TriageBody) -> dict:
        try:
            return svc.triage_result(body.session_id, case_id, body.decision, body.note, run_id=body.run_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/session/reset")
    def post_reset(body: ResetBody) -> dict:
        return svc.reset_session(body.session_id)

    @app.get("/api/reports/{session_id}/{run_id}/{filename}")
    def get_run_report_file(session_id: str, run_id: str, filename: str) -> FileResponse:
        for seg in (session_id, run_id, filename):
            if "/" in seg or "\\" in seg or ".." in seg:
                raise HTTPException(status_code=400, detail="Invalid report path")
        base = svc.reports_dir.resolve()
        target = (base / session_id / run_id / filename).resolve()
        if not target.is_relative_to(base) or not target.is_file():
            raise HTTPException(status_code=404, detail="Report file not found")
        return FileResponse(target)

    @app.get("/api/reports/{session_id}/{filename}")
    def get_report_file(session_id: str, filename: str) -> FileResponse:
        if "/" in filename or "\\" in filename or ".." in filename or ".." in session_id:
            raise HTTPException(status_code=400, detail="Invalid report path")
        base = svc.reports_dir.resolve()
        state = svc.get_state(session_id)
        latest_run_id = state.get("latest_run_id", "")
        if latest_run_id and "/" not in latest_run_id and "\\" not in latest_run_id and ".." not in latest_run_id:
            run_target = (base / session_id / latest_run_id / filename).resolve()
            if run_target.is_relative_to(base) and run_target.is_file():
                return FileResponse(run_target)
        target = (base / session_id / filename).resolve()
        if not target.is_relative_to(base) or not target.is_file():
            raise HTTPException(status_code=404, detail="Report file not found")
        return FileResponse(target)

    return app


app = create_app()


def main() -> None:
    import uvicorn

    parser = argparse.ArgumentParser(description="Run the local ERP QA web UI")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    uvicorn.run(app, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
