from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest

from sqlapp.values import BlobSize, Column, format_value, parse_value


def col(data_type, column_type=None, **kw):
    return Column("c", data_type, column_type or data_type, **kw)


@pytest.mark.parametrize(
    "column, text, value",
    [
        (col("int"), " -42 ", -42),
        (col("bigint"), "18446744073709551615", 18446744073709551615),
        (col("decimal", scale=2), "12.50", Decimal("12.50")),
        (col("decimal", scale=2), "12.5000", Decimal("12.5")),
        (col("decimal", scale=0), "1200", Decimal("1200")),
        (col("double"), "1e3", 1000.0),
        (col("date"), "2024-02-29", date(2024, 2, 29)),
        (col("datetime"), "2024-02-29 08:05", datetime(2024, 2, 29, 8, 5)),
        (col("datetime"), "2024-02-29", datetime(2024, 2, 29)),
        (col("datetime", fraction_digits=3), "2024-02-29T08:05:01.25",
         datetime(2024, 2, 29, 8, 5, 1, 250000)),
        (col("time"), "-01:30:00", -timedelta(hours=1, minutes=30)),
        (col("time"), "838:59:59", timedelta(hours=838, minutes=59, seconds=59)),
        (col("varchar"), "", ""),
        (col("varchar"), " keep spaces ", " keep spaces "),
        (col("binary"), "0x1aFF", b"\x1a\xff"),
        (col("set", "set('x','y')"), "y, x", "x,y"),
        (col("enum", "enum('a','b''c','d,e')"), "b'c", "b'c"),
        (col("json"), '{"a": 1}', '{"a": 1}'),
    ],
)
def test_parse(column, text, value):
    assert parse_value(text, column) == value


@pytest.mark.parametrize(
    "column, text",
    [
        (col("int"), "1.5"), (col("int"), ""), (col("int"), "1_000"), (col("int"), "abc"),
        (col("decimal", scale=2), "1.234"), (col("decimal", scale=2), "NaN"),
        (col("decimal", scale=2), "1,5"), (col("double"), "inf"),
        (col("date"), "2023-02-29"), (col("date"), "29/02/2024"),
        (col("datetime"), "2024-01-01 25:00:00"), (col("datetime"), "2024-01-01 10:00:00.5"),
        (col("time"), "10:75:00"), (col("binary"), "xyz"), (col("json"), "{a:1}"),
        (col("set", "set('x','y')"), "x,q"), (col("enum", "enum('a')"), "z"), (col("blob"), "a"),
    ],
)
def test_parse_rejects(column, text):
    with pytest.raises(ValueError):
        parse_value(text, column)


@pytest.mark.parametrize(
    "value, text",
    [
        (Decimal("0.00"), "0.00"), (Decimal("1E+3"), "1000"),
        (datetime(2024, 1, 2, 3, 4, 5), "2024-01-02 03:04:05"),
        (timedelta(hours=100, minutes=5), "100:05:00"),
        (-timedelta(minutes=30), "-00:30:00"),
        (b"\x00\xab", "0x00AB"), (BlobSize(2048), "<binary, 2,048 bytes>"), ("", ""),
    ],
)
def test_format(value, text):
    assert format_value(value) == text


def test_required():
    assert col("int", nullable=False).required
    assert not col("int", nullable=False, auto_increment=True).required
    assert not col("int", nullable=False, has_default=True).required
    assert not col("int", nullable=True).required
