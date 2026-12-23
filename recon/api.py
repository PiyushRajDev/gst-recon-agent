"""REST API and web page. Interactive documentation is at /docs."""

from __future__ import annotations

import json
import os
import sqlite3
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import Annotated, Any
from uuid import UUID, uuid4

import anthropic
from fastapi import (
    Depends,
    FastAPI,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
)
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from recon import __version__, agent, engine, synth
from recon.ingest import read_books, read_gstr2b
from recon.ingest.books import load_grid
from recon.mapping import FIELDS, find_header, missing_fields, propose_mapping
from recon.records import IngestError
from recon.report import draft_followup, to_excel

MAX_UPLOAD = 20 * 1024 * 1024
PAGE = Path(__file__).parent / "static" / "index.html"

app = FastAPI(title="GST Recon Agent", version=__version__)


def data_dir() -> Path:
    folder = Path(os.environ.get("RECON_DATA_DIR", "data"))
    folder.mkdir(parents=True, exist_ok=True)
    return folder


@app.exception_handler(IngestError)
def bad_file(_: Request, exc: IngestError) -> JSONResponse:
    return JSONResponse({"detail": str(exc)}, status_code=422)


def run_db(run_id: UUID) -> Iterator[sqlite3.Connection]:
    """Typing the id as a UUID also keeps path characters out of the file name."""
    path = data_dir() / f"{run_id}.db"
    if not path.exists():
        raise HTTPException(404, "Run not found")
    with closing(engine.connect(path, read_only=True)) as db:
        yield db


def read_upload(upload: UploadFile) -> bytes:
    content = upload.file.read(MAX_UPLOAD + 1)
    if len(content) > MAX_UPLOAD:
        raise HTTPException(413, "File is larger than 20 MB")
    return content


def parse_mapping(text: str) -> dict[str, str]:
    try:
        mapping = json.loads(text or "{}")
    except json.JSONDecodeError as exc:
        raise HTTPException(422, "mapping must be a JSON object") from exc
    if not isinstance(mapping, dict) or not set(mapping) <= set(FIELDS):
        raise HTTPException(422, f"mapping keys must be among: {', '.join(FIELDS)}")
    return {k: str(v) for k, v in mapping.items()}


def save_run(books: Any, gstr2b: Any, buyer: str, period: str) -> dict[str, Any]:
    run_id = uuid4()
    path = data_dir() / f"{run_id}.db"
    try:
        engine.reconcile(path, books, gstr2b, buyer, period)
    except Exception:
        path.unlink(missing_ok=True)
        raise
    with closing(engine.connect(path, read_only=True)) as db:
        return {"run_id": str(run_id), "mapping": books.mapping, "summary": engine.summary(db)}


Db = Annotated[sqlite3.Connection, Depends(run_db)]


@app.get("/", include_in_schema=False)
def page() -> FileResponse:
    policy = (
        "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'"
    )
    return FileResponse(PAGE, headers={"Content-Security-Policy": policy})


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {"status": "ok", "version": __version__, "ai": bool(os.environ.get("ANTHROPIC_API_KEY"))}


@app.post("/api/mapping")
def preview_mapping(books: Annotated[UploadFile, File()]) -> dict[str, Any]:
    """Show how a CSV or Excel register will be read, before reconciling it."""
    grid = load_grid(read_upload(books), books.filename or "")
    header_row, headers = find_header(grid)
    mapping = propose_mapping(headers, grid.iloc[header_row + 1 :])
    return {"columns": headers, "mapping": mapping, "missing": missing_fields(mapping)}


@app.post("/api/runs", status_code=201)
def create_run(
    books: Annotated[UploadFile, File(description="Tally .xml, .csv or .xlsx")],
    gstr2b: Annotated[UploadFile, File(description="GSTR-2B .json")],
    buyer: Annotated[str, Form(max_length=100)] = "",
    period: Annotated[str, Form(max_length=20)] = "",
    mapping: Annotated[str, Form(description="JSON: field to column name")] = "",
) -> dict[str, Any]:
    book_lines = read_books(read_upload(books), books.filename or "", parse_mapping(mapping))
    return save_run(book_lines, read_gstr2b(read_upload(gstr2b)), buyer, period)


@app.post("/api/demo", status_code=201)
def create_demo() -> dict[str, Any]:
    """Run on invented data, so the product can be tried without a real tax file."""
    data = synth.generate(400, seed=7)
    books = read_books(synth.to_messy_csv(data.books), "demo.csv")
    gstr2b = read_gstr2b(synth.to_gstr2b_json(data.gstr2b, "", "112026"))
    return save_run(books, gstr2b, "Demo Manufacturing Pvt Ltd (sample data)", "Nov 2026")


@app.get("/api/runs/{run_id}/summary")
def get_summary(db: Db) -> dict[str, Any]:
    return engine.summary(db)


@app.get("/api/runs/{run_id}/exceptions")
def get_exceptions(
    db: Db,
    status: Annotated[str | None, Query()] = None,
    supplier_gstin: Annotated[str | None, Query(max_length=15)] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict[str, Any]:
    if status and status not in engine.STATUSES:
        raise HTTPException(422, f"status must be one of: {', '.join(engine.STATUSES)}")
    return engine.list_exceptions(db, status, supplier_gstin, limit, offset)


@app.get("/api/runs/{run_id}/suppliers")
def get_suppliers(db: Db, limit: Annotated[int, Query(ge=1, le=500)] = 50) -> list[dict[str, Any]]:
    return engine.list_suppliers(db, limit)


@app.get("/api/runs/{run_id}/issues")
def get_issues(db: Db, limit: Annotated[int, Query(ge=1, le=1000)] = 200) -> list[dict[str, Any]]:
    return engine.list_issues(db, limit)


@app.get("/api/runs/{run_id}/suppliers/{gstin}/followup")
def get_followup(db: Db, gstin: str) -> dict[str, Any]:
    try:
        return draft_followup(db, gstin)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc


@app.get("/api/runs/{run_id}/export.xlsx")
def export(db: Db) -> Response:
    return Response(
        to_excel(db),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="gst-reconciliation.xlsx"'},
    )


class Question(BaseModel):
    question: str = Field(min_length=3, max_length=1000)


@app.post("/api/runs/{run_id}/ask")
def ask(db: Db, body: Question) -> dict[str, Any]:
    try:
        answer = agent.ask(db, body.question)
    except anthropic.APIError as exc:
        raise HTTPException(502, "The AI service did not answer. Try again shortly.") from exc
    return vars(answer)
