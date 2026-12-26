"""Document hub: upload instructions/BA reports/stories, split stories, retrieve context, export CSV."""

from __future__ import annotations

import csv
import io
import json
import re
import sqlite3
import xml.etree.ElementTree as ET
import zipfile
from datetime import UTC, datetime
from pathlib import Path

from .cases import CaseResult, TestCase

DOC_KINDS = {"instructions", "ba_report", "stories"}
MAX_DOC_BYTES = 10_000_000


def ensure_docs_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        """CREATE TABLE IF NOT EXISTS docs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            kind TEXT NOT NULL,
            name TEXT NOT NULL,
            text TEXT NOT NULL,
            created_at TEXT NOT NULL
        )"""
    )


def extract_text(filename: str, data: bytes) -> str:
    """Extract plain text from .txt, .md, .docx, or .pdf files."""
    if len(data) > MAX_DOC_BYTES:
        raise ValueError("File is over 10 MB")
    ext = Path(filename).suffix.lower()
    if ext in (".txt", ".md"):
        return data.decode("utf-8-sig", "replace")
    if ext == ".docx":
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if archive.getinfo("word/document.xml").file_size > 20_000_000:
                raise ValueError("Document is too large")
            ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
            root = ET.fromstring(archive.read("word/document.xml"))
            return "\n".join(
                "".join(t.text or "" for t in p.iter(ns + "t"))
                for p in root.iter(ns + "p")
            )
    if ext == ".pdf":
        try:
            from pypdf import PdfReader
        except ImportError as exc:
            raise ValueError("For PDF files run: pip install pypdf") from exc
        return "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(data)).pages)
    raise ValueError("Use .txt, .md, .docx or .pdf")


def add_document(db_path: Path, kind: str, name: str, data: bytes) -> dict:
    if kind not in DOC_KINDS:
        raise ValueError(f"Unsupported document kind: {kind}")
    text = extract_text(name, data).strip()
    if not text:
        raise ValueError("No readable text in this file")
    now = datetime.now(UTC).isoformat(timespec="seconds")
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path) as conn:
        ensure_docs_table(conn)
        cur = conn.execute(
            "INSERT INTO docs (kind, name, text, created_at) VALUES (?, ?, ?, ?)",
            (kind, Path(name).name, text, now),
        )
        conn.commit()
        doc_id = cur.lastrowid
    return {"id": doc_id, "kind": kind, "name": Path(name).name, "char_count": len(text)}


def list_documents(db_path: Path) -> list[dict]:
    if not db_path.is_file():
        return []
    with sqlite3.connect(db_path) as conn:
        ensure_docs_table(conn)
        rows = conn.execute(
            "SELECT id, kind, name, length(text) FROM docs ORDER BY id ASC"
        ).fetchall()
    return [
        {"id": row[0], "kind": row[1], "name": row[2], "char_count": row[3]}
        for row in rows
    ]


def delete_document(db_path: Path, doc_id: int) -> None:
    if not db_path.is_file():
        return
    with sqlite3.connect(db_path) as conn:
        ensure_docs_table(conn)
        conn.execute("DELETE FROM docs WHERE id = ?", (doc_id,))
        conn.commit()


def split_stories(docs: list[tuple[int, str]]) -> list[dict]:
    """Split story documents into individual user stories matching US-01 / User Story / As a ..."""
    out: list[dict] = []
    for doc_id, text in docs:
        head = r"(?:US[-_ ]?\d+|user story\b)"
        if not re.search(r"(?mi)^\s*(?:#+\s*)?" + head, text):
            head = r"as an? "
        parts = re.split(r"(?mi)^(?=\s*(?:#+\s*)?" + head + ")", text)
        found = [
            p.strip()
            for p in parts
            if re.match(r"(?i)\s*(?:#+\s*)?" + head, p)
        ] or [text.strip()]
        out.extend({"id": f"{doc_id}-{n}", "text": s} for n, s in enumerate(found, 1))
    return out


def list_stories(db_path: Path) -> list[dict]:
    if not db_path.is_file():
        return []
    with sqlite3.connect(db_path) as conn:
        ensure_docs_table(conn)
        rows = conn.execute(
            "SELECT id, text FROM docs WHERE kind = 'stories' ORDER BY id ASC"
        ).fetchall()
    return split_stories([(int(r[0]), str(r[1])) for r in rows])


def retrieve_context(texts: list[str], story: str, limit: int = 4000) -> str:
    """Rank paragraphs by shared word overlap with the story text."""
    def words(s: str) -> set[str]:
        return set(re.findall(r"\w{4,}", s.lower()))

    story_words = words(story)
    paras = [p.strip() for t in texts for p in re.split(r"\n\s*\n", t) if p.strip()]
    paras.sort(key=lambda p: -len(words(p) & story_words))
    return "\n\n".join(paras)[:limit]


def _csv_safe(value: object) -> str:
    text = str(value if value is not None else "")
    if re.match(r"^[=+\-@]", text):
        return "'" + text
    return text


def export_cases_csv(cases: list[TestCase], results: list[CaseResult] | None = None) -> str:
    """Export test cases (and optional results) to CSV with formula-injection protection."""
    res_map = {r.case_id: r for r in (results or [])}
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\r\n")
    writer.writerow(["ID", "Title", "Requirement", "App", "Engine", "Type", "Priority", "Steps", "Expected", "Actual", "Status"])
    for c in cases:
        res = res_map.get(c.id)
        steps_json = json.dumps([s.model_dump() for s in c.steps])
        writer.writerow([
            _csv_safe(c.id),
            _csv_safe(c.title),
            _csv_safe(c.requirement),
            _csv_safe(c.app),
            _csv_safe(c.engine),
            _csv_safe(c.type),
            _csv_safe(c.priority),
            _csv_safe(steps_json),
            _csv_safe(c.expected),
            _csv_safe(res.observed if res else ""),
            _csv_safe(res.status if res else c.status),
        ])
    return "\ufeff" + buf.getvalue()
