"""Synthetic purchase books and GSTR-2B with a known answer for every document.

No real taxpayer data is used. Company names and GSTINs are invented; the GSTINs carry
correct check digits so that validation is exercised properly.
"""

from __future__ import annotations

import csv
import io
import json
import random
from dataclasses import dataclass, replace
from datetime import date, timedelta
from typing import Any
from xml.sax.saxutils import escape

from recon.clean import gstin_check_digit

_FIRST = ("Asha", "Nila", "Kaveri", "Vindhya", "Deccan", "Malwa", "Konkan", "Sutlej", "Aravali",
          "Godavari", "Satpura", "Narmada", "Chambal", "Tapti", "Nilgiri", "Doab")  # fmt: skip
_SECOND = ("Steel", "Packaging", "Polymers", "Logistics", "Textiles", "Electricals", "Chemicals",
           "Foods", "Papers", "Tools", "Castings", "Software")  # fmt: skip
_LETTERS = "ABCDEFGHJKLMNPQRSTUVWXYZ"
_WEIGHTS = {
    "MATCHED": 58, "FORMAT_VARIANT": 14, "MISSING_IN_2B": 7, "MISSING_IN_BOOKS": 5,
    "VALUE_MISMATCH": 4, "DOC_NO_PREFIX": 3, "DOC_NO_TYPO": 3, "GSTIN_TYPO": 2,
    "DUPLICATE": 2, "ITC_BLOCKED": 1, "TAX_HEAD": 1,
}  # fmt: skip
EXPECTED = {
    "MATCHED": "MATCHED", "FORMAT_VARIANT": "MATCHED", "MISSING_IN_2B": "MISSING_IN_2B",
    "MISSING_IN_BOOKS": "MISSING_IN_BOOKS", "VALUE_MISMATCH": "VALUE_MISMATCH",
    "DOC_NO_PREFIX": "DOC_NO_MISMATCH", "DOC_NO_TYPO": "DOC_NO_MISMATCH",
    "GSTIN_TYPO": "GSTIN_MISMATCH", "DUPLICATE": "MATCHED", "ITC_BLOCKED": "ITC_BLOCKED",
    "TAX_HEAD": "TAX_HEAD_MISMATCH",
}  # fmt: skip


@dataclass(frozen=True)
class Doc:
    gstin: str
    name: str
    number: str
    day: date
    taxable: int  # rupees
    rate: int
    interstate: bool
    blocked: bool = False

    @property
    def heads(self) -> tuple[float, float, float]:
        tax = round(self.taxable * self.rate / 100, 2)
        half = round(tax / 2, 2)
        return (tax, 0.0, 0.0) if self.interstate else (0.0, half, half)


@dataclass
class Dataset:
    books: list[Doc]
    gstr2b: list[Doc]
    # (books position or None, 2B position or None, expected status)
    truth: list[tuple[int | None, int | None, str]]


def make_gstin(rng: random.Random, state: str) -> str:
    pan = "".join(rng.choices(_LETTERS, k=5)) + f"{rng.randrange(10000):04d}" + rng.choice(_LETTERS)
    first = f"{state}{pan}1Z"
    return first + gstin_check_digit(first)


def _swap_neighbours(rng: random.Random, text: str) -> str:
    spots = [
        i for i in range(len(text) - 1) if text[i] != text[i + 1] and text[i : i + 2].isalnum()
    ]
    i = rng.choice(spots)
    return text[:i] + text[i + 1] + text[i] + text[i + 2 :]


def _reformat(rng: random.Random, number: str) -> str:
    return rng.choice(
        [
            number.lower(),
            number.replace("/", "-"),
            number.replace("/", ""),
            number.replace("/", " "),
        ]
    )


def generate(documents: int = 400, seed: int = 7, start: date = date(2026, 11, 1)) -> Dataset:
    rng = random.Random(seed)
    suppliers = []
    for n in range(max(8, documents // 25)):
        state = rng.choice(["29", "29", "27", "33", "06", "24"])
        name = (
            f"{rng.choice(_FIRST)} {rng.choice(_SECOND)} {rng.choice(['Pvt Ltd', 'LLP', '& Co'])}"
        )
        suppliers.append(
            {
                "gstin": make_gstin(rng, state), "name": name, "interstate": state != "29",
                "prefix": rng.choice(["INV/26-27/", "TI/", f"{name[:2].upper()}/2627/", "B/"]),
                "next": rng.randrange(1, 4000), "monthly": rng.choice([None, None, 25000, 48000]),
                "silent": n % 17 == 5,  # filed nothing this period
            }
        )  # fmt: skip
    data = Dataset([], [], [])

    def add(books: Doc | None, gstr: Doc | None, status: str) -> None:
        b = g = None
        if books:
            data.books.append(books)
            b = len(data.books) - 1
        if gstr:
            data.gstr2b.append(gstr)
            g = len(data.gstr2b) - 1
        data.truth.append((b, g, status))

    for _ in range(documents):
        s: dict[str, Any] = rng.choice(suppliers)
        s["next"] += 1  # consecutive numbers make near-miss matches a real hazard
        amount = s["monthly"] if s["monthly"] and rng.random() < 0.6 else rng.randrange(500, 400000)
        doc = Doc(
            s["gstin"], s["name"], f"{s['prefix']}{s['next']:04d}",
            start + timedelta(days=rng.randrange(30)), amount, rng.choice([5, 18, 18, 18, 40]),
            s["interstate"],
        )  # fmt: skip
        kind = rng.choices(list(_WEIGHTS), list(_WEIGHTS.values()))[0]
        if s["silent"]:
            kind = "MISSING_IN_2B"
        want = EXPECTED[kind]
        if kind == "MATCHED":
            add(doc, doc, want)
        elif kind == "FORMAT_VARIANT":
            add(replace(doc, number=_reformat(rng, doc.number)), doc, want)
        elif kind == "MISSING_IN_2B":
            add(doc, None, want)
        elif kind == "MISSING_IN_BOOKS":
            add(None, doc, want)
        elif kind == "VALUE_MISMATCH":
            wrong = max(100, int(amount * rng.choice([0.9, 1.1, 1.25])) + rng.randrange(20, 90))
            add(replace(doc, taxable=wrong), doc, want)
        elif kind == "DOC_NO_PREFIX":
            add(replace(doc, number=doc.number.rsplit("/", 1)[1]), doc, want)
        elif kind == "DOC_NO_TYPO":
            head, tail = doc.number.rsplit("/", 1)
            if len(set(tail)) == 1:
                tail_typo = tail[:-1] + str((int(tail[-1]) + 5) % 10)
            else:
                tail_typo = _swap_neighbours(rng, tail)
            add(replace(doc, number=f"{head}/{tail_typo}"), doc, want)
        elif kind == "GSTIN_TYPO":
            typo = doc.gstin[:2] + _swap_neighbours(rng, doc.gstin[2:12]) + doc.gstin[12:]
            add(replace(doc, gstin=typo), doc, want)
        elif kind == "DUPLICATE":
            add(doc, doc, want)
            later = rng.choice([0, 0, 3])
            add(replace(doc, day=doc.day + timedelta(days=later)), None, "DUPLICATE_IN_BOOKS")
        elif kind == "ITC_BLOCKED":
            add(doc, replace(doc, blocked=True), want)
        elif kind == "TAX_HEAD":
            add(replace(doc, interstate=not doc.interstate), doc, want)
    return data


def to_gstr2b_json(docs: list[Doc], buyer: str, period: str) -> bytes:
    suppliers: dict[str, dict[str, Any]] = {}
    for d in docs:
        igst, cgst, sgst = d.heads
        entry = suppliers.setdefault(d.gstin, {"ctin": d.gstin, "trdnm": d.name, "inv": []})
        entry["inv"].append(
            {
                "inum": d.number, "typ": "R", "dt": d.day.strftime("%d-%m-%Y"), "rev": "N",
                "val": round(d.taxable + igst + cgst + sgst, 2), "txval": d.taxable,
                "igst": round(igst, 2), "cgst": round(cgst, 2), "sgst": round(sgst, 2), "cess": 0,
                "itcavl": "N" if d.blocked else "Y", "rsn": "P" if d.blocked else "",
            }
        )  # fmt: skip
    body = {"gstin": buyer, "rtnprd": period, "docdata": {"b2b": list(suppliers.values())}}
    return json.dumps({"data": body}, indent=1).encode()


def _indian(amount: float) -> str:
    whole, fraction = f"{amount:.2f}".split(".")
    head, tail = whole[:-3], whole[-3:]
    while head:
        tail, head = f"{head[-2:]},{tail}", head[:-2]
    return f"{tail}.{fraction}"


def to_messy_csv(docs: list[Doc]) -> bytes:
    """A register the way it is exported: title lines, renamed headers, commas, a total row."""
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["Demo Manufacturing Pvt Ltd"])
    writer.writerow(["Purchase Register", "", "Nov-2026"])
    writer.writerow([])
    writer.writerow(["Sl", "Vendor", "Party GSTIN/UIN", "Bill No.", "Bill Date", "Basic Amount",
                     "Integrated Tax", "Central Tax", "State/UT Tax", "Gross"])  # fmt: skip
    for n, d in enumerate(docs, 1):
        heads = d.heads
        writer.writerow([n, d.name, d.gstin, d.number, d.day.strftime("%d/%m/%Y"),
                         _indian(d.taxable), *(_indian(h) if h else "-" for h in heads),
                         _indian(d.taxable + sum(heads))])  # fmt: skip
    writer.writerow(["", "Grand Total", "", "", "", _indian(sum(d.taxable for d in docs))])
    return out.getvalue().encode()


def to_tally_xml(docs: list[Doc]) -> bytes:
    def entry(ledger: str, amount: float) -> str:
        return (
            f"<ALLLEDGERENTRIES.LIST><LEDGERNAME>{escape(ledger)}</LEDGERNAME>"
            f"<AMOUNT>{amount:.2f}</AMOUNT></ALLLEDGERENTRIES.LIST>"
        )

    vouchers = []
    for n, d in enumerate(docs, 1):
        igst, cgst, sgst = d.heads
        lines = [entry(d.name, d.taxable + igst + cgst + sgst), entry("Purchase", -d.taxable)]
        taxes = (("Input IGST", igst), ("Input CGST", cgst), ("Input SGST", sgst))
        lines += [entry(ledger, -amount) for ledger, amount in taxes if amount]
        vouchers.append(
            f'<TALLYMESSAGE><VOUCHER VCHTYPE="Purchase"><DATE>{d.day:%Y%m%d}</DATE>'
            f"<VOUCHERNUMBER>{n}</VOUCHERNUMBER><REFERENCE>{escape(d.number)}</REFERENCE>"
            f"<PARTYLEDGERNAME>{escape(d.name)}</PARTYLEDGERNAME><PARTYGSTIN>{d.gstin}</PARTYGSTIN>"
            f"<NARRATION>&#4; Imported</NARRATION>{''.join(lines)}</VOUCHER></TALLYMESSAGE>"
        )
    return (
        "<ENVELOPE><BODY><IMPORTDATA><REQUESTDATA>"
        + "".join(vouchers)
        + "</REQUESTDATA></IMPORTDATA></BODY></ENVELOPE>"
    ).encode()
