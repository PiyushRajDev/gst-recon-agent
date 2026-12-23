import io
import json
from uuid import uuid4

import pytest
from conftest import SUPPLIER
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from recon import synth
from recon.api import app
from recon.cli import main


@pytest.fixture
def client(tmp_path, monkeypatch) -> TestClient:
    monkeypatch.setenv("RECON_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    return TestClient(app)


def files(books: bytes, name: str = "b.csv", gstr: bytes | None = None) -> dict:
    default = synth.to_gstr2b_json(synth.generate(20, 1).gstr2b, "", "112026")
    return {"books": (name, books), "gstr2b": ("g.json", gstr or default)}


def test_upload_to_export(client) -> None:
    data = synth.generate(150, seed=5)
    gstr = synth.to_gstr2b_json(data.gstr2b, "", "112026")
    reply = client.post(
        "/api/runs", files=files(synth.to_tally_xml(data.books), "t.xml", gstr), data={"buyer": "B"}
    )
    assert reply.status_code == 201, reply.text
    run = f"/api/runs/{reply.json()['run_id']}"
    summary = client.get(f"{run}/summary").json()
    assert summary == reply.json()["summary"] and summary["buyer"] == "B"

    page = client.get(f"{run}/exceptions", params={"status": "MISSING_IN_2B", "limit": 5}).json()
    assert {r["status"] for r in page["rows"]} == {"MISSING_IN_2B"}
    draft = client.get(f"{run}/suppliers/{page['rows'][0]['supplier_gstin']}/followup").json()
    assert page["rows"][0]["doc_no"] in draft["body"]
    assert client.get(f"{run}/suppliers").json()[0]["risk_rank"] == 1
    assert client.get(f"{run}/issues").status_code == 200

    book = load_workbook(io.BytesIO(client.get(f"{run}/export.xlsx").content))
    assert book.sheetnames == ["Summary", "Exceptions", "Suppliers", "Data issues"]
    total = client.get(f"{run}/exceptions").json()["total"]
    assert book["Exceptions"].max_row == total + 1


def test_demo_page_and_health(client) -> None:
    assert "GST Recon Agent" in client.get("/").text
    assert client.get("/api/health").json()["ai"] is False
    run = client.post("/api/demo").json()["run_id"]
    answer = client.post(f"/api/runs/{run}/ask", json={"question": "What is at risk?"}).json()
    assert answer["mode"] == "offline"


def test_mapping_preview_then_override(client) -> None:
    text = (
        f"GSTIN,Kagaz,Invoice Date,Taxable Value,IGST\n{SUPPLIER},A1,05-11-2026,1000,180\n".encode()
    )
    preview = client.post("/api/mapping", files={"books": ("b.csv", text)}).json()
    assert preview["missing"] == ["doc_no"] and "Kagaz" in preview["columns"]
    assert client.post("/api/runs", files=files(text)).status_code == 422
    fixed = client.post(
        "/api/runs", files=files(text), data={"mapping": json.dumps({"doc_no": "Kagaz"})}
    )
    assert fixed.status_code == 201
    assert (
        client.post("/api/runs", files=files(text), data={"mapping": '{"x": 1}'}).status_code == 422
    )
    assert client.post("/api/runs", files=files(text), data={"mapping": "{"}).status_code == 422


def test_bad_requests(client, monkeypatch, tmp_path) -> None:
    bad = client.post("/api/runs", files=files(b"nothing here"))
    assert bad.status_code == 422 and "header row" in bad.json()["detail"]
    assert client.get(f"/api/runs/{uuid4()}/summary").status_code == 404
    assert client.get("/api/runs/..%2f..%2fetc/summary").status_code in (404, 422)
    run = client.post("/api/demo").json()["run_id"]
    assert client.get(f"/api/runs/{run}/exceptions", params={"status": "X"}).status_code == 422
    assert client.get(f"/api/runs/{run}/suppliers/NOPE/followup").status_code == 404
    monkeypatch.setattr("recon.api.MAX_UPLOAD", 10)
    assert client.post("/api/runs", files=files(b"x" * 11)).status_code == 413
    assert len(list(tmp_path.glob("*.db"))) == 1  # failed runs leave nothing behind


def test_uploaded_formula_is_not_live_in_excel(client) -> None:
    text = f"GSTIN,Invoice No,Invoice Date,Taxable Value,IGST,Vendor\n{SUPPLIER},A1,05-11-2026,1000,180,=1+1\n"
    run = client.post("/api/runs", files=files(text.encode())).json()["run_id"]
    sheet = load_workbook(io.BytesIO(client.get(f"/api/runs/{run}/export.xlsx").content))[
        "Exceptions"
    ]
    cells = [c for row in sheet.iter_rows() for c in row if c.value and "1+1" in str(c.value)]
    assert cells and all(c.data_type == "s" for c in cells)


def test_command_line(tmp_path, capsys, monkeypatch) -> None:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.chdir(tmp_path)
    assert main(["sample", "in", "--documents", "60"]) == 0
    command = ["run", "in/purchase_register.csv", "in/gstr2b.json"]
    assert main(command) == 0
    assert "Claimable now" in capsys.readouterr().out
    assert main(command) == 1  # will not overwrite an earlier run
    assert main(["ask", "run.db", "What next?"]) == 0
