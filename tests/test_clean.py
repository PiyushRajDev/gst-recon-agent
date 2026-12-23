import pytest

from recon.clean import (
    doc_key,
    edit_distance,
    format_inr,
    is_valid_gstin,
    parse_date,
    parse_paise,
)


@pytest.mark.parametrize(
    ("text", "paise"),
    [
        ("1,23,456.50", 12345650), ("₹ 500", 50000), ("Rs. 12.345", 1235), ("(250.00)", -25000),
        ("99.00 Cr", -9900), ("-5", -500), ("", 0), ("-", 0), (None, 0), ("abc", None),
        ("1.2.3", None), ("Infinity", None),
    ],
)  # fmt: skip
def test_parse_paise(text: str, paise: int) -> None:
    assert parse_paise(text) == paise


@pytest.mark.parametrize(
    "text",
    ["2026-11-05", "05-11-2026", "05/11/2026", "5-Nov-2026", "05-Nov-26", "20261105", "46331",
     "2026-11-05 00:00:00"],
)  # fmt: skip
def test_dates_are_read_day_first(text: str) -> None:
    assert parse_date(text) == "2026-11-05"


def test_unreadable_dates_are_none() -> None:
    assert parse_date("31/02/2026") is None
    assert parse_date("soon") is None


def test_gstin_check_digit() -> None:
    # 27AAPFU0939F1ZV is the widely published example of a valid GSTIN.
    assert is_valid_gstin("27AAPFU0939F1ZV")
    assert not is_valid_gstin("27AAPFU0939F1ZW")
    assert not is_valid_gstin("27AAPFU0993F1ZV")  # swapped digits


def test_doc_key_ignores_formatting_but_not_content() -> None:
    assert doc_key("inv/26-27/0042") == doc_key("INV 26-27 42") == doc_key("INV-26-27-042")
    assert doc_key("INV/42") != doc_key("INV/420")
    assert doc_key("000") == "0"


def test_edit_distance() -> None:
    assert edit_distance("1342", "1324") == 1  # neighbours swapped
    assert edit_distance("kitten", "sitting") == 3
    assert edit_distance("abc", "xyzuvw") > 2


def test_format_inr() -> None:
    assert format_inr(1234567890) == "₹1,23,45,678.90"
    assert format_inr(-50) == "-₹0.50"
