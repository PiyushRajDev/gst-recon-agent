from __future__ import annotations

from dataclasses import dataclass, field

from recon.clean import clean_gstin, is_valid_gstin, parse_date, parse_paise


class IngestError(ValueError):
    """The file cannot be used. The message is written for the person who uploaded it."""


@dataclass(frozen=True)
class Issue:
    source: str
    row_ref: str
    severity: str  # "error": row left out. "warning": row kept.
    code: str
    message: str


@dataclass(frozen=True)
class Line:
    source: str  # "books" or "gstr2b"
    row_ref: str
    supplier_gstin: str
    supplier_name: str
    doc_no: str
    doc_type: str  # "INV" or "CN"
    doc_date: str
    taxable: int
    igst: int
    cgst: int
    sgst: int
    cess: int
    itc_available: int = 1
    itc_reason: str = ""


@dataclass
class ReadResult:
    lines: list[Line] = field(default_factory=list)
    issues: list[Issue] = field(default_factory=list)
    mapping: dict[str, str] = field(default_factory=dict)

    def add(self, source: str, row_ref: str, raw: dict[str, object], **extra: object) -> None:
        """Validate one raw row. Bad rows become issues, never silent drops."""

        def note(severity: str, code: str, message: str) -> None:
            self.issues.append(Issue(source, row_ref, severity, code, message))

        doc_no = str(raw.get("doc_no") or "").strip()
        gstin = clean_gstin(raw.get("supplier_gstin"))
        if not doc_no:
            return note("error", "MISSING_DOC_NO", "Row has no invoice number.")
        if not gstin:
            return note("error", "MISSING_GSTIN", f"{doc_no}: no supplier GSTIN.")
        doc_date = parse_date(raw.get("doc_date"))
        if doc_date is None:
            return note("error", "BAD_DATE", f"{doc_no}: cannot read date {raw.get('doc_date')!r}.")
        amounts: dict[str, int] = {}
        for name in ("taxable", "igst", "cgst", "sgst", "cess"):
            parsed = parse_paise(raw.get(name))
            if parsed is None:
                return note(
                    "error", "BAD_AMOUNT", f"{doc_no}: cannot read {name} {raw.get(name)!r}."
                )
            amounts[name] = parsed
        if not is_valid_gstin(gstin):
            note("warning", "INVALID_GSTIN", f"{doc_no}: {gstin} fails the GSTIN check digit.")
        if amounts["igst"] and (amounts["cgst"] or amounts["sgst"]):
            note("warning", "MIXED_TAX_HEADS", f"{doc_no}: has both IGST and CGST/SGST.")
        if abs(amounts["cgst"] - amounts["sgst"]) > 100:
            note("warning", "CGST_SGST_UNEQUAL", f"{doc_no}: CGST and SGST differ.")
        doc_type = str(raw.get("doc_type") or "INV")
        if doc_type == "CN" or amounts["taxable"] < 0:
            doc_type = "CN"
            amounts = {k: -abs(v) for k, v in amounts.items()}
        self.lines.append(
            Line(
                source=source,
                row_ref=row_ref,
                supplier_gstin=gstin,
                supplier_name=str(raw.get("supplier_name") or "").strip(),
                doc_no=doc_no,
                doc_type=doc_type,
                doc_date=doc_date,
                **amounts,  # type: ignore[arg-type]
                **extra,  # type: ignore[arg-type]
            )
        )
