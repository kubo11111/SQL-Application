"""Database access: connecting, reading the schema, and row-level CRUD.

Values always travel as bound parameters. Table and column names cannot be
bound, so they are checked against the schema and quoted by `quote_name`.
This module does not import Qt.
"""

from __future__ import annotations

import ssl
import time
from collections.abc import Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

import pymysql
from pymysql.constants import CLIENT, FIELD_TYPE
from pymysql.converters import conversions

from .values import BlobSize, Column, parse_value

PAGE_SIZE = 100
COUNT_LIMIT = 100_000  # counting stops here so huge tables stay responsive
PREVIEW_CHARS = 300  # how much of a long text the grid downloads
_IDLE_CHECK_SECONDS = 30
_LOST_CODES = {2003, 2006, 2013, 2055, 4031}


class DatabaseError(Exception):
    """A failure with a message suitable for showing to the user."""


class ConnectionLost(DatabaseError):
    pass


class ConflictError(DatabaseError):
    """The row is no longer what the user was looking at."""


@dataclass(frozen=True)
class ConnectionSettings:
    host: str = "127.0.0.1"
    port: int = 3306
    user: str = "root"
    password: str = field(default="", repr=False)
    database: str = ""
    use_tls: bool = False
    ca_file: str = ""

    @property
    def label(self) -> str:
        return f"{self.user}@{self.host}:{self.port}/{self.database}"


@dataclass(frozen=True)
class TableSummary:
    name: str
    is_view: bool


@dataclass(frozen=True)
class Table:
    name: str
    columns: tuple[Column, ...]
    is_view: bool = False
    key: tuple[str, ...] = ()  # columns that identify one row; empty if none do
    transactional: bool = True
    # (child table, delete rule) for foreign keys that act when a row is deleted
    delete_effects: tuple[tuple[str, str], ...] = ()

    def column(self, name: str) -> Column:
        for column in self.columns:
            if column.name == name:
                return column
        raise DatabaseError(f"Column “{name}” isn't in table “{self.name}”. Refresh and try again.")

    @property
    def can_insert(self) -> bool:
        return not self.is_view

    @property
    def can_modify(self) -> bool:
        return not self.is_view and bool(self.key)

    @property
    def restriction(self) -> str:
        """Why some actions are unavailable, or an empty string."""
        if self.is_view:
            return "This is a view, so its rows can't be changed here."
        if not self.key:
            return (
                "This table has no primary key or usable unique key, so a single row can't be "
                "identified safely. You can view and add rows, but not edit or delete them."
            )
        return ""


@dataclass(frozen=True)
class Filter:
    column: str
    operator: str  # a key of FILTER_OPERATORS
    text: str = ""


FILTER_OPERATORS = {
    "contains": "contains",
    "eq": "equals",
    "ne": "does not equal",
    "gt": "is greater than",
    "lt": "is less than",
    "null": "is NULL",
    "notnull": "is not NULL",
}


@dataclass(frozen=True)
class Page:
    rows: tuple[tuple[Any, ...], ...]
    offset: int
    has_next: bool


def quote_name(name: str) -> str:
    # PyMySQL fills parameters in with %-formatting, so a literal % is doubled.
    return "`" + name.replace("`", "``").replace("%", "%%") + "`"


def _bit_to_int(data: bytes) -> int:
    return int.from_bytes(data, "big")


def _translate(exc: Exception) -> DatabaseError:
    code = exc.args[0] if exc.args and isinstance(exc.args[0], int) else 0
    detail = str(exc.args[1]) if len(exc.args) > 1 else str(exc)
    if isinstance(exc, pymysql.err.InterfaceError) or code in _LOST_CODES:
        return ConnectionLost(f"The connection to the database was lost.\n\n{detail}".strip())
    hints = {
        1045: "The server rejected the user name or password.",
        1044: "This user isn't allowed to use that database.",
        1049: "That database doesn't exist on the server.",
        1062: "Another row already has this value in a column that must be unique.",
        1142: "This user doesn't have permission to do that.",
        1143: "This user doesn't have permission to do that.",
        1205: "Another program is holding a lock on this row. Try again in a moment.",
        1213: "Another program was changing the same rows. Try again.",
        1451: "Other rows still refer to this one, so it can't be changed or deleted.",
        1452: "This refers to a row that doesn't exist in the related table.",
    }
    hint = hints.get(code)
    return DatabaseError(f"{hint}\n\n{detail}" if hint else detail or type(exc).__name__)


class Database:
    """One connection. Not thread-safe: use it from a single worker thread."""

    def __init__(self, settings: ConnectionSettings):
        self.settings = settings
        self._conn: pymysql.connections.Connection | None = None
        self._last_used = 0.0
        self._is_mariadb = False

    # -- connection -------------------------------------------------------

    def connect(self) -> str:
        """Open the connection and return the server version."""
        self.close()
        s = self.settings
        options: dict[str, Any] = {}
        try:
            if s.use_tls:
                # Built here because PyMySQL skips the host name check when no CA file is given.
                options["ssl"] = ssl.create_default_context(cafile=s.ca_file or None)
            self._conn = pymysql.connect(
                host=s.host,
                port=s.port,
                user=s.user,
                password=s.password,
                database=s.database,
                charset="utf8mb4",
                autocommit=True,
                connect_timeout=10,
                read_timeout=120,
                write_timeout=60,
                # Report matched rather than changed rows, so saving an identical
                # value isn't mistaken for a missing row.
                client_flag=CLIENT.FOUND_ROWS,
                conv={**conversions, FIELD_TYPE.BIT: _bit_to_int},
                **options,
            )
            self._last_used = time.monotonic()
            # Strict mode makes the server reject values that don't fit instead of
            # silently trimming them. A short lock wait keeps the app responsive.
            self._query(
                "SET SESSION sql_mode = CONCAT_WS(',', NULLIF(@@SESSION.sql_mode, ''), "
                "'STRICT_ALL_TABLES'), innodb_lock_wait_timeout = 10"
            )
            version = str(self._query("SELECT VERSION()")[0][0])
            self._is_mariadb = "mariadb" in version.lower()
            return version
        except pymysql.MySQLError as exc:
            self.close()
            if exc.args and exc.args[0] == 2003:
                raise DatabaseError(
                    f"Couldn't reach a server at {s.host}:{s.port}. Check the host and port, "
                    f"and that the server is running.\n\n{exc.args[-1]}"
                ) from exc
            raise _translate(exc) from exc
        except (OSError, ValueError, RuntimeError) as exc:
            self.close()
            raise DatabaseError(f"Couldn't connect: {exc}") from exc

    def close(self) -> None:
        conn, self._conn = self._conn, None
        if conn is not None:
            try:
                conn.close()
            except pymysql.MySQLError:
                pass

    def _ready(self) -> pymysql.connections.Connection:
        """The live connection. After a drop, reconnects before any statement is sent."""
        if self._conn is not None and time.monotonic() - self._last_used > _IDLE_CHECK_SECONDS:
            try:
                self._conn.ping(reconnect=False)
            except (pymysql.MySQLError, OSError):
                self.close()
        if self._conn is None:
            self.connect()
        self._last_used = time.monotonic()
        assert self._conn is not None
        return self._conn

    @contextmanager
    def _cursor(self):
        conn = self._ready()
        try:
            with conn.cursor() as cursor:
                yield cursor
        except (pymysql.MySQLError, OSError) as exc:
            error = _translate(exc) if isinstance(exc, pymysql.MySQLError) else ConnectionLost(
                f"The connection to the database was lost.\n\n{exc}"
            )
            if isinstance(error, ConnectionLost):
                self.close()
            raise error from exc

    def _query(self, sql: str, args: Sequence[Any] = ()) -> tuple[tuple[Any, ...], ...]:
        with self._cursor() as cursor:
            cursor.execute(sql, tuple(args))
            return tuple(cursor.fetchall())

    @contextmanager
    def _transaction(self, table: Table):
        """All statements inside succeed together or none do. Never retried."""
        conn = self._ready()
        committing = not table.transactional  # there, each statement is final at once
        try:
            with self._cursor() as cursor:
                conn.begin()
                yield cursor
                committing = True
                conn.commit()
        except ConnectionLost as exc:
            if committing:
                raise ConnectionLost(
                    "The connection dropped while saving, so the change may or may not have been "
                    "saved. Refresh and check before trying again."
                ) from exc
            raise
        except BaseException:
            if self._conn is not None:
                try:
                    self._conn.rollback()
                except (pymysql.MySQLError, OSError):
                    self.close()
            raise

    # -- schema -----------------------------------------------------------

    def list_tables(self) -> list[TableSummary]:
        rows = self._query(
            "SELECT TABLE_NAME, TABLE_TYPE FROM information_schema.TABLES "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_TYPE <> 'SEQUENCE' ORDER BY TABLE_NAME"
        )
        return [TableSummary(name, "VIEW" in kind) for name, kind in rows]

    def describe(self, name: str) -> Table:
        found = self._query(
            "SELECT t.TABLE_TYPE, e.TRANSACTIONS FROM information_schema.TABLES t "
            "LEFT JOIN information_schema.ENGINES e ON e.ENGINE = t.ENGINE "
            "WHERE t.TABLE_SCHEMA = DATABASE() AND t.TABLE_NAME = %s",
            (name,),
        )
        if not found:
            raise DatabaseError(f"Table “{name}” no longer exists. Refresh the table list.")
        columns = tuple(
            self._make_column(*row)
            for row in self._query(
                "SELECT COLUMN_NAME, DATA_TYPE, COLUMN_TYPE, IS_NULLABLE, COLUMN_DEFAULT, EXTRA, "
                "NUMERIC_SCALE, DATETIME_PRECISION FROM information_schema.COLUMNS "
                "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s ORDER BY ORDINAL_POSITION",
                (name,),
            )
        )
        if "VIEW" in found[0][0]:
            return Table(name, columns, is_view=True)
        effects = self._query(
            "SELECT DISTINCT TABLE_NAME, DELETE_RULE "
            "FROM information_schema.REFERENTIAL_CONSTRAINTS "
            "WHERE UNIQUE_CONSTRAINT_SCHEMA = DATABASE() AND REFERENCED_TABLE_NAME = %s "
            "AND DELETE_RULE IN ('CASCADE', 'SET NULL') ORDER BY TABLE_NAME",
            (name,),
        )
        return Table(
            name,
            columns,
            key=self._find_key(name, columns),
            transactional=found[0][1] == "YES",
            delete_effects=effects,
        )

    def _make_column(
        self, name, data_type, column_type, nullable, default, extra, scale, precision
    ) -> Column:
        extra = (extra or "").upper()
        is_nullable = nullable == "YES"
        # MySQL marks expression defaults in EXTRA.
        has_default = default is not None or is_nullable or "DEFAULT_GENERATED" in extra
        # MariaDB reports defaults as SQL: NULL is the word, and strings are quoted.
        if default is not None and self._is_mariadb:
            if default == "NULL":
                default = None
            elif len(default) > 1 and default[0] == default[-1] == "'":
                default = default[1:-1].replace("''", "'")
        return Column(
            name=name,
            data_type=data_type.lower(),
            column_type=column_type,
            nullable=is_nullable,
            default=default,
            has_default=has_default,
            auto_increment="AUTO_INCREMENT" in extra,
            generated="VIRTUAL" in extra or "STORED" in extra or "PERSISTENT" in extra,
            scale=scale,
            fraction_digits=precision or 0,
        )

    def _find_key(self, name: str, columns: tuple[Column, ...]) -> tuple[str, ...]:
        """The primary key, or else the shortest unique key that can't hold NULL."""
        indexes: dict[str, list[str | None]] = {}
        for index, column in self._query(
            "SELECT INDEX_NAME, COLUMN_NAME FROM information_schema.STATISTICS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s AND NON_UNIQUE = 0 "
            "ORDER BY INDEX_NAME, SEQ_IN_INDEX",
            (name,),
        ):
            indexes.setdefault(index, []).append(column)
        # Floats don't compare reliably; expression indexes have no column name.
        usable = {c.name for c in columns if not c.nullable and c.kind != "float"}
        candidates = [
            (index != "PRIMARY", len(names), index, tuple(names))
            for index, names in indexes.items()
            if all(n in usable for n in names)
        ]
        return min(candidates)[3] if candidates else ()

    # -- reading ----------------------------------------------------------

    def fetch_page(
        self,
        table: Table,
        offset: int = 0,
        limit: int = PAGE_SIZE,
        sort: str | None = None,
        descending: bool = False,
        where: Filter | None = None,
    ) -> Page:
        """One page of rows. Long texts are shortened and BLOBs replaced by their size."""
        condition, args = self._condition(table, where)
        order = []
        if sort is not None:
            table.column(sort)
            order.append(quote_name(sort) + (" DESC" if descending else ""))
        # The key breaks ties, so rows can't repeat or go missing between pages.
        order += [quote_name(k) for k in table.key if k != sort]
        rows = self._query(
            f"SELECT {self._select_list(table, preview=True)} FROM {quote_name(table.name)}"
            + condition
            + (f" ORDER BY {', '.join(order)}" if order else "")
            + " LIMIT %s OFFSET %s",
            (*args, limit + 1, offset),
        )
        return Page(
            tuple(self._wrap_blobs(table, row) for row in rows[:limit]), offset, len(rows) > limit
        )

    def count_rows(self, table: Table, where: Filter | None = None) -> int:
        """Number of matching rows, capped at COUNT_LIMIT + 1."""
        condition, args = self._condition(table, where)
        return self._query(
            f"SELECT COUNT(*) FROM (SELECT 1 FROM {quote_name(table.name)}{condition} "
            "LIMIT %s) AS counted",
            (*args, COUNT_LIMIT + 1),
        )[0][0]

    def fetch_row(self, table: Table, key: Sequence[Any]) -> dict[str, Any]:
        """The full, current row, for editing."""
        rows = self._query(
            f"SELECT {self._select_list(table)} FROM {quote_name(table.name)} "
            f"WHERE {self._key_condition(table)}",
            self._key_args(table, key),
        )
        if len(rows) != 1:
            raise ConflictError("This row no longer exists. Refresh to see the current data.")
        return dict(zip((c.name for c in table.columns), self._wrap_blobs(table, rows[0])))

    @staticmethod
    def key_of(table: Table, row: Sequence[Any]) -> tuple[Any, ...]:
        """Pull the key values out of a row returned by `fetch_page`."""
        positions = {c.name: i for i, c in enumerate(table.columns)}
        return tuple(row[positions[name]] for name in table.key)

    @staticmethod
    def _select_list(table: Table, preview: bool = False) -> str:
        parts = []
        for column in table.columns:
            name = quote_name(column.name)
            if column.name in table.key:
                parts.append(name)
            elif column.kind == "blob":
                parts.append(f"OCTET_LENGTH({name})")
            elif preview and column.is_long_text:
                parts.append(f"LEFT({name}, {PREVIEW_CHARS})")
            else:
                parts.append(name)
        return ", ".join(parts)

    @staticmethod
    def _wrap_blobs(table: Table, row: Sequence[Any]) -> tuple[Any, ...]:
        return tuple(
            BlobSize(value) if c.kind == "blob" and isinstance(value, int) else value
            for c, value in zip(table.columns, row)
        )

    @staticmethod
    def _condition(table: Table, where: Filter | None) -> tuple[str, tuple[Any, ...]]:
        if where is None:
            return "", ()
        column = table.column(where.column)
        name = quote_name(column.name)
        if where.operator == "null":
            return f" WHERE {name} IS NULL", ()
        if where.operator == "notnull":
            return f" WHERE {name} IS NOT NULL", ()
        if column.kind == "blob":
            raise DatabaseError("Binary columns can only be filtered by NULL or not NULL.")
        if where.operator == "contains":
            pattern = where.text
            subject = f"CAST({name} AS CHAR)"
            if column.kind == "binary":
                subject = f"HEX({name})"
                pattern = pattern[2:] if pattern[:2].lower() == "0x" else pattern
            elif column.kind == "text" or column.is_long_text and column.kind != "json":
                subject = name
            for special in "|%_":
                pattern = pattern.replace(special, "|" + special)
            return f" WHERE {subject} LIKE %s ESCAPE '|'", (f"%{pattern}%",)
        try:
            value = where.text if column.kind == "json" else parse_value(where.text, column)
        except ValueError as exc:
            raise DatabaseError(f"Can't filter “{column.name}”: {exc}") from None
        if column.kind == "json":
            name = f"CAST({name} AS CHAR)"
        try:
            condition = {
                "eq": f"{name} = %s",
                "ne": f"NOT ({name} <=> %s)",  # also matches NULL
                "gt": f"{name} > %s",
                "lt": f"{name} < %s",
            }[where.operator]
        except KeyError:
            raise DatabaseError(f"Unknown filter “{where.operator}”.") from None
        return f" WHERE {condition}", (value,)

    @staticmethod
    def _key_condition(table: Table) -> str:
        if not table.can_modify:
            raise DatabaseError(table.restriction)
        return " AND ".join(f"{quote_name(name)} = %s" for name in table.key)

    @staticmethod
    def _key_args(table: Table, key: Sequence[Any]) -> tuple[Any, ...]:
        if len(key) != len(table.key):
            raise DatabaseError("The row's key doesn't match the table. Refresh and try again.")
        return tuple(key)

    # -- writing ----------------------------------------------------------

    def insert_row(self, table: Table, values: dict[str, Any]) -> None:
        """Add a row. Columns missing from `values` get their default."""
        if not table.can_insert:
            raise DatabaseError(table.restriction)
        self._check_writable(table, values)
        names = ", ".join(quote_name(n) for n in values)
        marks = ", ".join(["%s"] * len(values))
        with self._transaction(table) as cursor:
            cursor.execute(
                f"INSERT INTO {quote_name(table.name)} ({names}) VALUES ({marks})",
                tuple(values.values()),
            )

    def update_row(
        self,
        table: Table,
        key: Sequence[Any],
        original: dict[str, Any],
        changes: dict[str, Any],
    ) -> None:
        """Save `changes`, provided those columns still hold their `original` values."""
        condition = self._key_condition(table)
        key_args = self._key_args(table, key)
        if not changes:
            return
        self._check_writable(table, changes)
        target = quote_name(table.name)
        names = [quote_name(n) for n in changes]
        with self._transaction(table) as cursor:
            cursor.execute(
                f"SELECT {', '.join(names)} FROM {target} WHERE {condition} FOR UPDATE", key_args
            )
            current = cursor.fetchall()
            if len(current) != 1:
                raise ConflictError(
                    "This row was deleted or its key changed since you opened it. "
                    "Nothing was saved."
                )
            stale = [n for n, now in zip(changes, current[0]) if now != original[n]]
            if stale:
                raise ConflictError(
                    f"Someone else changed {', '.join(stale)} since you opened this row. "
                    "Nothing was saved. Close this form and open the row again to see the "
                    "current values."
                )
            matched = cursor.execute(
                f"UPDATE {target} SET {', '.join(f'{n} = %s' for n in names)} WHERE {condition}",
                (*changes.values(), *key_args),
            )
            if matched != 1:
                raise ConflictError("The row could not be matched exactly. Nothing was saved.")

    def delete_rows(self, table: Table, keys: Sequence[Sequence[Any]]) -> int:
        """Delete every listed row, or none of them if any one fails.

        Engines without transactions (such as MyISAM) can't undo the rows already
        deleted when a later one fails; the error then says how many went.
        """
        condition = self._key_condition(table)
        with self._transaction(table) as cursor:
            for done, key in enumerate(keys):
                matched = cursor.execute(
                    f"DELETE FROM {quote_name(table.name)} WHERE {condition}",
                    self._key_args(table, key),
                )
                if matched != 1:
                    outcome = (
                        "nothing was deleted"
                        if table.transactional or not done
                        else f"deleting stopped after {done} of {len(keys)} rows"
                    )
                    raise ConflictError(
                        f"One of the selected rows no longer exists, so {outcome}. "
                        "Refresh and select again."
                    )
        return len(keys)

    @staticmethod
    def _check_writable(table: Table, values: dict[str, Any]) -> None:
        for name in values:
            if not table.column(name).editable:
                raise DatabaseError(f"Column “{name}” can't be edited here.")
