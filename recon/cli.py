"""Command line: `recon run`, `recon ask`, `recon sample`, `recon serve`."""

from __future__ import annotations

import argparse
import sys
from contextlib import closing
from pathlib import Path

from recon import agent, engine, synth
from recon.clean import format_inr
from recon.ingest import read_books, read_gstr2b
from recon.records import IngestError
from recon.report import to_excel


def _inr(value: float) -> str:
    return format_inr(round(value * 100))


def _run(args: argparse.Namespace) -> None:
    mapping = dict(pair.split("=", 1) for pair in args.map)
    books = read_books(args.books.read_bytes(), args.books.name, mapping)
    gstr2b = read_gstr2b(args.gstr2b.read_bytes())
    if args.db.exists():
        raise IngestError(f"{args.db} already exists. Choose another --db path.")
    engine.reconcile(args.db, books, gstr2b, args.buyer, args.period)
    with closing(engine.connect(args.db, read_only=True)) as db:
        s = engine.summary(db)
        print(f"Credit in books   {_inr(s['books_tax']):>18}")
        print(f"Claimable now     {_inr(s['claimable']):>18}")
        print(f"At risk           {_inr(s['at_risk']):>18}")
        print(f"Not yet booked    {_inr(s['not_booked']):>18}\n")
        for row in s["by_status"]:
            print(f"{row['status']:<20}{row['documents']:>6}{_inr(row['at_risk']):>18}")
        if s["rows_left_out"]:
            print(
                f"\n{s['rows_left_out']} rows could not be read. See 'Data issues' in the workbook."
            )
        args.out.write_bytes(to_excel(db))
    print(f"\nWorkbook: {args.out}\nDatabase: {args.db}")


def _ask(args: argparse.Namespace) -> None:
    with closing(engine.connect(args.db, read_only=True)) as db:
        answer = agent.ask(db, args.question)
    print(answer.text)
    if answer.unverified_amounts:
        print(f"\nNot confirmed by the data: {', '.join(answer.unverified_amounts)}")


def _sample(args: argparse.Namespace) -> None:
    args.folder.mkdir(parents=True, exist_ok=True)
    data = synth.generate(args.documents, args.seed)
    files = {
        "purchase_register.csv": synth.to_messy_csv(data.books),
        "tally_vouchers.xml": synth.to_tally_xml(data.books),
        "gstr2b.json": synth.to_gstr2b_json(data.gstr2b, "", "112026"),
    }
    for name, content in files.items():
        (args.folder / name).write_bytes(content)
        print(args.folder / name)


def _serve(args: argparse.Namespace) -> None:
    import uvicorn

    uvicorn.run("recon.api:app", host=args.host, port=args.port)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="recon", description=__doc__)
    commands = parser.add_subparsers(required=True)

    run = commands.add_parser("run", help="reconcile two files")
    run.add_argument("books", type=Path)
    run.add_argument("gstr2b", type=Path)
    run.add_argument("--map", action="append", default=[], metavar="FIELD=COLUMN")
    run.add_argument("--buyer", default="")
    run.add_argument("--period", default="")
    run.add_argument("--db", type=Path, default=Path("run.db"))
    run.add_argument("--out", type=Path, default=Path("reconciliation.xlsx"))
    run.set_defaults(action=_run)

    ask = commands.add_parser("ask", help="ask about a finished run")
    ask.add_argument("db", type=Path)
    ask.add_argument("question")
    ask.set_defaults(action=_ask)

    sample = commands.add_parser("sample", help="write invented input files")
    sample.add_argument("folder", type=Path)
    sample.add_argument("--documents", type=int, default=400)
    sample.add_argument("--seed", type=int, default=7)
    sample.set_defaults(action=_sample)

    serve = commands.add_parser("serve", help="start the web app")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    serve.set_defaults(action=_serve)

    args = parser.parse_args(argv)
    try:
        args.action(args)
    except (IngestError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
