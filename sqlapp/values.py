"""Conversion between database values and the text shown in the grid and forms.

Nothing here depends on Qt or on a live connection.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

_INTEGERS = {"tinyint", "smallint", "mediumint", "int", "integer", "bigint", "year", "bit"}
_BINARY = {"binary", "varbinary"}
_LONG_TEXT = {"text", "mediumtext", "longtext", "json"}
_BLOBS = {
    "tinyblob", "blob", "mediumblob", "longblob", "vector",
    "geometry", "point", "linestring", "polygon", "multipoint",
    "multilinestring", "multipolygon", "geometrycollection", "geomcollection",
}


@dataclass(frozen=True)
class Column:
    name: str
    data_type: str  # e.g. "varchar"
    column_type: str  # e.g. "varchar(50)"
    nullable: bool = True
    default: str | None = None
    has_default: bool = False  # the server fills it in when the column is left out
    auto_increment: bool = False
    generated: bool = False
    scale: int | None = None  # digits after the decimal point
    fraction_digits: int = 0  # sub-second digits of time types

    @property
    def kind(self) -> str:
        t = self.data_type
        if t in _INTEGERS:
            return "int"
        if t in ("decimal", "numeric"):
            return "decimal"
        if t in ("float", "double"):
            return "float"
        if t == "date":
            return "date"
        if t in ("datetime", "timestamp"):
            return "datetime"
        if t in ("time", "enum", "set", "json"):
            return t
        if t in _BINARY:
            return "binary"
        if t in _BLOBS:
            return "blob"
        return "text"

    @property
    def is_long_text(self) -> bool:
        return self.data_type in _LONG_TEXT

    @property
    def is_numeric(self) -> bool:
        return self.kind in ("int", "decimal", "float")

    @property
    def editable(self) -> bool:
        return not self.generated and self.kind != "blob"

    @property
    def required(self) -> bool:
        """True when an INSERT that leaves this column out would be rejected."""
        return not (self.nullable or self.has_default or self.auto_increment or self.generated)

    @property
    def options(self) -> list[str]:
        """The allowed members of an ENUM or SET column."""
        if self.data_type not in ("enum", "set"):
            return []
        found = re.findall(r"'((?:[^']|'')*)'", self.column_type)
        return [item.replace("''", "'") for item in found]


@dataclass(frozen=True)
class BlobSize:
    """Stands in for BLOB content, which is never downloaded."""

    length: int


def format_value(value: Any) -> str:
    """Text for a non-NULL value. Callers show NULL in their own way."""
    if value is None:
        return ""
    if isinstance(value, BlobSize):
        return f"<binary, {value.length:,} bytes>"
    if isinstance(value, (bytes, bytearray)):
        return "0x" + bytes(value).hex().upper()
    if isinstance(value, datetime):
        return value.isoformat(sep=" ")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, timedelta):
        return _format_time(value)
    if isinstance(value, Decimal):
        return format(value, "f")
    return str(value)


def _format_time(value: timedelta) -> str:
    sign = "-" if value < timedelta(0) else ""
    value = abs(value)
    minutes, seconds = divmod(value.days * 86400 + value.seconds, 60)
    hours, minutes = divmod(minutes, 60)
    text = f"{sign}{hours:02}:{minutes:02}:{seconds:02}"
    return f"{text}.{value.microseconds:06}" if value.microseconds else text


def parse_value(text: str, column: Column) -> Any:
    """Turn typed text into a value for `column`, or raise ValueError with a readable reason."""
    kind = column.kind
    if kind == "text":
        return text
    if kind == "blob":
        raise ValueError("Binary content can't be edited here.")
    if kind == "set":
        return _parse_set(text, column)
    if kind == "enum":
        if text not in column.options:
            raise ValueError("Choose one of: " + ", ".join(column.options))
        return text
    if kind == "json":
        try:
            json.loads(text)
        except ValueError as exc:
            raise ValueError(f"Not valid JSON: {exc}") from None
        return text
    if kind == "binary":
        digits = text.strip()
        if digits[:2].lower() == "0x":
            digits = digits[2:]
        try:
            return bytes.fromhex(digits)
        except ValueError:
            raise ValueError("Enter hexadecimal digits, for example 0x1A2B.") from None

    text = text.strip()
    if not text:
        raise ValueError("Enter a value.")
    return {
        "int": _parse_int,
        "decimal": _parse_decimal,
        "float": _parse_float,
        "date": _parse_date,
        "datetime": _parse_datetime,
        "time": _parse_time,
    }[kind](text, column)


def _parse_int(text: str, column: Column) -> int:
    if not re.fullmatch(r"[+-]?[0-9]+", text):
        raise ValueError("Enter a whole number.")
    return int(text)


def _parse_decimal(text: str, column: Column) -> Decimal:
    try:
        value = Decimal(text)
    except InvalidOperation:
        value = Decimal("NaN")
    if "_" in text or not value.is_finite():
        raise ValueError("Enter a number, using a point for decimals (12.50).")
    # The server would round extra digits without reporting it.
    if column.scale is not None and -value.normalize().as_tuple().exponent > column.scale:
        raise ValueError(f"This column keeps {column.scale} decimal places.")
    return value


def _parse_float(text: str, column: Column) -> float:
    try:
        value = float(text)
    except ValueError:
        value = math.nan
    if "_" in text or not math.isfinite(value):
        raise ValueError("Enter a number, using a point for decimals (12.5).")
    return value


def _parse_date(text: str, column: Column) -> date:
    if re.fullmatch(r"[0-9]{4}-[0-9]{1,2}-[0-9]{1,2}", text):
        try:
            return date(*map(int, text.split("-")))
        except ValueError:
            pass
    raise ValueError("Enter a real date as YYYY-MM-DD.")


def _parse_datetime(text: str, column: Column) -> datetime:
    match = re.fullmatch(
        r"([0-9]{4})-([0-9]{1,2})-([0-9]{1,2})"
        r"(?:[ T]([0-9]{1,2}):([0-9]{2})(?::([0-9]{2})(?:\.([0-9]{1,6}))?)?)?",
        text,
    )
    if match:
        *parts, fraction = match.groups()
        micros = _micros(fraction, column)
        try:
            return datetime(*(int(p or 0) for p in parts), micros)
        except ValueError:
            pass
    raise ValueError("Enter a real date and time as YYYY-MM-DD HH:MM:SS.")


def _parse_time(text: str, column: Column) -> timedelta:
    match = re.fullmatch(
        r"(-?)([0-9]{1,3}):([0-5][0-9])(?::([0-5][0-9])(?:\.([0-9]{1,6}))?)?", text
    )
    if not match:
        raise ValueError("Enter a time as HH:MM:SS.")
    sign, hours, minutes, seconds, fraction = match.groups()
    value = timedelta(
        hours=int(hours), minutes=int(minutes), seconds=int(seconds or 0),
        microseconds=_micros(fraction, column),
    )
    return -value if sign else value


def _micros(fraction: str | None, column: Column) -> int:
    if not fraction:
        return 0
    if len(fraction.rstrip("0")) > column.fraction_digits:
        if column.fraction_digits == 0:
            raise ValueError("This column doesn't keep fractions of a second.")
        raise ValueError(f"This column keeps {column.fraction_digits} digits of a second.")
    return int(fraction.ljust(6, "0"))


def _parse_set(text: str, column: Column) -> str:
    chosen = [part.strip() for part in text.split(",") if part.strip()]
    unknown = [part for part in chosen if part not in column.options]
    if unknown:
        raise ValueError(
            f"Not allowed: {', '.join(unknown)}. Choose from: {', '.join(column.options)}"
        )
    return ",".join(option for option in column.options if option in chosen)
