"""Readers that turn each source format into the same `Line` records."""

from recon.ingest.books import read_books
from recon.ingest.gstr2b import read_gstr2b
from recon.records import IngestError, Issue, Line, ReadResult

__all__ = ["IngestError", "Issue", "Line", "ReadResult", "read_books", "read_gstr2b"]
