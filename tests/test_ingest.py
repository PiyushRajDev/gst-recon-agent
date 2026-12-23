import io
import json

import pandas as pd
import pytest
from conftest import SUPPLIER

from recon import synth
from recon.ingest import read_books, read_gstr2b
from recon.records import IngestError

HEADER = "Vendor GSTIN,Invoice No,Invoice Date,Taxable Value,IGST,CGST,SGST\n"


def test_every_books_format_reads_the_same() -> None:
    docs = synth.generate(120, seed=4).books
    from_csv = read_books(synth.to_messy_csv(docs), "a.csv").lines
    from_xml = read_books(synth.to_tally_xml(docs), "a.xml").lines
    sheet = io.BytesIO()
    header = ["Vendor GSTIN", "Invoice No", "Invoice Date", "Taxable Value", "IGST", "CGST", "SGST"]
    rows = [[d.gstin, d.number, d.day, d.taxable, *d.heads] for d in docs]
    pd.DataFrame([["Register", *[""] * 6], header, *rows]).to_excel(
        sheet, header=False, index=False
    )
    from_excel = read_books(sheet.getvalue(), "a.xlsx").lines

    def essence(lines: list) -> list:
        return [
            (x.supplier_gstin, x.doc_no, x.doc_date, x.taxable, x.igst, x.cgst, x.sgst)
            for x in lines
        ]

    assert len(from_csv) == len(docs)
    assert essence(from_csv) == essence(from_xml) == essence(from_excel)


def test_bad_rows_are_reported_not_dropped() -> None:
    body = (
        f"{SUPPLIER},A1,05-11-2026,1000,180,0,0\n"
        f"{SUPPLIER},A2,someday,1000,180,0,0\n"
        f"{SUPPLIER},A3,05-11-2026,lots,180,0,0\n"
        ",A4,05-11-2026,1000,180,0,0\n"
        f"{SUPPLIER},,05-11-2026,1000,180,0,0\n"
        "29ABCDE1234F1Z0,A6,05-11-2026,1000,180,0,0\n"
    )
    result = read_books((HEADER + body).encode(), "x.csv")
    assert [x.doc_no for x in result.lines] == ["A1", "A6"]
    assert {(i.code, i.severity) for i in result.issues} == {
        ("BAD_DATE", "error"), ("BAD_AMOUNT", "error"), ("MISSING_GSTIN", "error"),
        ("MISSING_DOC_NO", "error"), ("INVALID_GSTIN", "warning"),
    }  # fmt: skip


def test_unknown_headers_can_be_mapped_by_hand() -> None:
    text = f"GSTIN,Kagaz,Invoice Date,Taxable Value,IGST\n{SUPPLIER},A1,05-11-2026,1000,180\n"
    with pytest.raises(IngestError, match=r"Could not map: doc_no.*Kagaz"):
        read_books(text.encode(), "x.csv")
    assert read_books(text.encode(), "x.csv", {"doc_no": "Kagaz"}).lines[0].doc_no == "A1"
    with pytest.raises(IngestError, match="not in the file: Nope"):
        read_books(text.encode(), "x.csv", {"doc_no": "Nope"})


def test_tax_rate_columns_are_not_taken_for_amounts() -> None:
    text = f"GSTIN,Invoice No,Invoice Date,Taxable Value,IGST %,IGST Amount\n{SUPPLIER},A1,05-11-2026,1000,18,180\n"
    assert read_books(text.encode(), "x.csv").lines[0].igst == 18000


def test_tally_debit_note_reduces_credit_and_sales_are_skipped() -> None:
    def voucher(kind: str, number: str) -> str:
        return (
            f'<VOUCHER VCHTYPE="{kind}"><DATE>20261105</DATE><REFERENCE>{number}</REFERENCE>'
            f"<PARTYLEDGERNAME>P</PARTYLEDGERNAME><PARTYGSTIN>{SUPPLIER}</PARTYGSTIN>"
            "<ALLLEDGERENTRIES.LIST><LEDGERNAME>P</LEDGERNAME><AMOUNT>1180</AMOUNT></ALLLEDGERENTRIES.LIST>"
            "<ALLLEDGERENTRIES.LIST><LEDGERNAME>Purchases</LEDGERNAME><AMOUNT>-1000</AMOUNT></ALLLEDGERENTRIES.LIST>"
            "<ALLLEDGERENTRIES.LIST><LEDGERNAME>Input IGST 18%</LEDGERNAME><AMOUNT>-180</AMOUNT></ALLLEDGERENTRIES.LIST>"
            "<ALLLEDGERENTRIES.LIST><LEDGERNAME>Round Off</LEDGERNAME><AMOUNT>-0.4</AMOUNT></ALLLEDGERENTRIES.LIST></VOUCHER>"
        )

    xml = f"<ENVELOPE>{voucher('Purchase', 'A1')}{voucher('Sales', 'S1')}{voucher('Debit Note', 'D1')}</ENVELOPE>"
    lines = read_books(xml.encode(), "x.xml").lines
    assert [(x.doc_no, x.doc_type, x.taxable, x.igst) for x in lines] == [
        ("A1", "INV", 100000, 18000), ("D1", "CN", -100000, -18000),
    ]  # fmt: skip


def test_xml_entity_attack_is_refused() -> None:
    bomb = b'<!DOCTYPE x [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;">]><ENVELOPE>&b;</ENVELOPE>'
    with pytest.raises(IngestError, match="not valid XML"):
        read_books(bomb, "x.xml")


@pytest.mark.parametrize(
    "wrap", [lambda t: {"data": {"docdata": t}}, lambda t: {"data": t}, lambda t: t]
)
def test_gstr2b_nesting_variants(wrap) -> None:
    invoice = {
        "inum": "A1",
        "dt": "05-11-2026",
        "txval": 1000,
        "igst": 180,
        "itcavl": "N",
        "rsn": "P",
    }
    note = {"ntnum": "C1", "typ": "C", "dt": "06-11-2026", "items": [{"txval": 100, "igst": 18}]}
    tables = {
        "b2b": [{"ctin": SUPPLIER, "trdnm": "Asha", "inv": [invoice]}],
        "cdnr": [{"ctin": SUPPLIER, "nt": [note]}],
        "impg": [{"x": 1}],
    }
    result = read_gstr2b(json.dumps(wrap(tables)).encode())
    assert [(x.doc_no, x.doc_type, x.igst, x.itc_available) for x in result.lines] == [
        ("A1", "INV", 18000, 0), ("C1", "CN", -1800, 1),
    ]  # fmt: skip
    assert [i.code for i in result.issues] == ["TABLE_NOT_READ"]


@pytest.mark.parametrize("content", [b"not json", b"{}", b'{"b2b": []}', b"[1]"])
def test_unusable_gstr2b_is_explained(content: bytes) -> None:
    with pytest.raises(IngestError):
        read_gstr2b(content)


@pytest.mark.parametrize(
    ("name", "content"),
    [("a.pdf", b"x"), ("a.xlsx", b"not a zip"), ("a.csv", b"a,b\n1,2\n"), ("a.csv", b"")],
)
def test_unusable_books_are_explained(name: str, content: bytes) -> None:
    with pytest.raises(IngestError):
        read_books(content, name)
