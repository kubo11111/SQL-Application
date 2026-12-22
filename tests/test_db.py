from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest

from sqlapp import db as dbmod
from sqlapp.db import ConflictError, ConnectionLost, Database, DatabaseError, Filter
from sqlapp.values import BlobSize

WEIRD = "we`ird 100%% %s"


def rows(db, table, **kw):
    return db.fetch_page(table, **kw).rows


def test_create_read_update_delete(db, sandbox):
    t = db.describe("people")
    db.insert_row(t, {"name": "Žofie", "joined": date(2024, 5, 1)})
    assert rows(db, t) == ((1, "Žofie", None, Decimal("1.50"), date(2024, 5, 1)),)

    original = db.fetch_row(t, (1,))
    db.update_row(t, (1,), original, {"nick": "", "score": Decimal("9.99")})
    assert sandbox.sql("SELECT name, nick, score FROM people") == (("Žofie", "", Decimal("9.99")),)

    assert db.delete_rows(t, [(1,)]) == 1
    assert sandbox.sql("SELECT COUNT(*) FROM people") == ((0,),)


def test_insert_with_only_defaults(db, sandbox):
    sandbox.sql("CREATE TABLE d (id INT AUTO_INCREMENT PRIMARY KEY, v INT DEFAULT 7)")
    db.insert_row(db.describe("d"), {})
    assert sandbox.sql("SELECT * FROM d") == ((1, 7),)


def test_schema(db):
    tables = {t.name: t.is_view for t in db.list_tables()}
    assert tables["people_view"] is True and tables["people"] is False and WEIRD in tables
    people = db.describe("people")
    assert people.key == ("id",) and people.column("id").auto_increment
    assert people.column("name").required and not people.column("nick").required
    assert people.column("nick").default is None
    assert people.delete_effects == (("visits", "CASCADE"),)
    assert db.describe("unique_only").key == ("code",)
    kinds = db.describe("kinds")
    assert kinds.column("e").options == ["a", "b'c", "d,e"]
    assert kinds.column("twice").generated and kinds.column("dt3").fraction_digits == 3
    assert not db.describe("isam").transactional and people.transactional


def test_defaults_read_the_same_on_both_servers(db, sandbox):
    sandbox.sql(
        "CREATE TABLE d (id INT PRIMARY KEY, a VARCHAR(9) NOT NULL DEFAULT 'it''s', "
        "b VARCHAR(9) NOT NULL DEFAULT '', c INT NOT NULL DEFAULT 0, "
        "e DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, f INT)"
    )
    columns = {c.name: c for c in db.describe("d").columns}
    assert [columns[n].default for n in "abcf"] == ["it's", "", "0", None]
    assert all(columns[n].has_default for n in "abcef") and columns["id"].required


def test_null_and_empty_string_stay_distinct(db, sandbox):
    t = db.describe("people")
    db.insert_row(t, {"name": "a", "nick": None})
    db.insert_row(t, {"name": "b", "nick": ""})
    assert [r[2] for r in rows(db, t)] == [None, ""]
    assert [r[1] for r in rows(db, t, where=Filter("nick", "null"))] == ["a"]
    assert [r[1] for r in rows(db, t, where=Filter("nick", "eq", ""))] == ["b"]
    with pytest.raises(ConflictError):
        db.update_row(t, (1,), {"nick": ""}, {"nick": "x"})


def test_composite_key_touches_one_row(db, sandbox):
    sandbox.sql("INSERT INTO pairs VALUES (1,'x','p'),(1,'y','q'),(2,'x','r')")
    t = db.describe("pairs")
    assert t.key == ("a", "b")
    db.update_row(t, (1, "y"), {"note": "q", "b": "y"}, {"note": "new", "b": "z"})
    db.delete_rows(t, [(1, "x")])
    assert sandbox.sql("SELECT * FROM pairs ORDER BY a") == ((1, "z", "new"), (2, "x", "r"))


def test_keyless_tables_and_views_are_protected(db, sandbox):
    sandbox.sql("INSERT INTO keyless VALUES (1, NULL), (1, NULL)")
    t = db.describe("keyless")
    assert t.can_insert and not t.can_modify and "no primary key" in t.restriction
    for attempt in (
        lambda: db.update_row(t, (), {"x": 1}, {"x": 2}),
        lambda: db.delete_rows(t, [()]),
        lambda: db.fetch_row(t, ()),
    ):
        with pytest.raises(DatabaseError):
            attempt()
    with pytest.raises(DatabaseError):
        db.insert_row(db.describe("people_view"), {"name": "x"})
    assert sandbox.sql("SELECT COUNT(*) FROM keyless WHERE x = 1") == ((2,),)


def test_odd_names(db, sandbox):
    t = db.describe(WEIRD)
    db.insert_row(t, {"the `id`": 1, "50% off": "yes", "a b": 3})
    row = db.fetch_row(t, (1,))
    db.update_row(t, (1,), row, {"50% off": "no"})
    found = rows(db, t, sort="50% off", where=Filter("50% off", "contains", "n"))
    assert found == ((1, "no", 3),) and db.count_rows(t) == 1
    db.delete_rows(t, [(1,)])
    assert db.count_rows(t) == 0


@pytest.mark.parametrize("nasty", ["'; DROP TABLE people; -- ", "\\' OR 1=1 -- ", "%s %d %", "`", '"'])
def test_values_are_never_run_as_sql(db, sandbox, nasty):
    t = db.describe("people")
    db.insert_row(t, {"name": nasty})
    db.insert_row(t, {"name": "bystander"})
    assert [r[1] for r in rows(db, t, where=Filter("name", "eq", nasty))] == [nasty]
    assert [r[1] for r in rows(db, t, where=Filter("name", "contains", nasty))] == [nasty]
    assert sandbox.sql("SELECT COUNT(*) FROM people") == ((2,),)


def test_unknown_names_are_refused(db):
    t = db.describe("people")
    bad = "id` = 1 OR `id"
    for attempt in (
        lambda: rows(db, t, sort=bad),
        lambda: rows(db, t, where=Filter(bad, "eq", "1")),
        lambda: rows(db, t, where=Filter("id", "= 1 OR", "1")),
        lambda: db.insert_row(t, {bad: 1}),
        lambda: db.describe("nope"),
    ):
        with pytest.raises(DatabaseError):
            attempt()


def test_failed_multi_delete_changes_nothing(db, sandbox):
    sandbox.sql("INSERT INTO people (name) VALUES ('a'),('b'),('c')")
    sandbox.sql("INSERT INTO pets VALUES (1, 2)")
    t = db.describe("people")
    with pytest.raises(DatabaseError, match="Other rows still refer"):
        db.delete_rows(t, [(1,), (2,), (3,)])
    with pytest.raises(ConflictError, match="nothing was deleted"):
        db.delete_rows(t, [(1,), (99,)])
    assert sandbox.sql("SELECT COUNT(*) FROM people") == ((3,),)


def test_multi_delete_is_honest_without_transactions(db, sandbox):
    sandbox.sql("INSERT INTO isam VALUES (1,1),(2,2)")
    with pytest.raises(ConflictError, match="stopped after 1 of 2"):
        db.delete_rows(db.describe("isam"), [(1,), (99,)])


def test_edit_conflicts(db, sandbox):
    sandbox.sql("INSERT INTO people (name, nick) VALUES ('a', 'old')")
    t = db.describe("people")
    original = db.fetch_row(t, (1,))
    sandbox.sql("UPDATE people SET nick = 'theirs'")
    with pytest.raises(ConflictError, match="nick"):
        db.update_row(t, (1,), original, {"nick": "mine"})
    assert sandbox.sql("SELECT nick FROM people") == (("theirs",),)
    db.update_row(t, (1,), original, {"name": "A"})  # a different column is no conflict
    assert sandbox.sql("SELECT name, nick FROM people") == (("A", "theirs"),)
    sandbox.sql("DELETE FROM people")
    with pytest.raises(ConflictError, match="deleted"):
        db.update_row(t, (1,), original, {"name": "B"})
    with pytest.raises(ConflictError):
        db.fetch_row(t, (1,))


def test_saving_an_identical_value_is_not_a_conflict(db, sandbox):
    sandbox.sql("INSERT INTO people (name) VALUES ('a')")
    t = db.describe("people")
    db.update_row(t, (1,), db.fetch_row(t, (1,)), {"name": "a"})


def test_every_kind_survives_an_edit(db, sandbox):
    t = db.describe("kinds")
    values = {
        "id": 1, "big": 2**64 - 1, "flags": 513, "f": 1.5, "d": 0.1,
        "dt": datetime(2024, 1, 2, 3, 4, 5), "dt3": datetime(2024, 1, 2, 3, 4, 5, 250000),
        "t": -timedelta(hours=1, minutes=30), "y": 2024, "e": "b'c", "s": "x,z",
        "js": '{"k": "ž"}', "txt": "line 1\r\nline 2 😀", "bin": b"\x00\xff'\\", "short": "abc",
    }
    db.insert_row(t, values)
    sandbox.sql("UPDATE kinds SET blb = REPEAT('x', 5000)")
    row = db.fetch_row(t, (1,))
    assert {k: row[k] for k in values} == values
    assert row["blb"] == BlobSize(5000) and row["twice"] == 2
    db.update_row(t, (1,), row, {k: v for k, v in values.items() if k != "id"})
    assert db.fetch_row(t, (1,)) == row
    for name in ("blb", "twice"):
        with pytest.raises(DatabaseError):
            db.update_row(t, (1,), row, {name: 1})


def test_values_that_do_not_fit_are_rejected(db, sandbox):
    sandbox.sql("INSERT INTO kinds (id, short) VALUES (1, 'abc')")
    t = db.describe("kinds")
    with pytest.raises(DatabaseError):
        db.update_row(t, (1,), db.fetch_row(t, (1,)), {"short": "abcd"})
    assert sandbox.sql("SELECT short FROM kinds") == (("abc",),)


def test_strict_mode_is_on(db):
    assert "STRICT_ALL_TABLES" in db._query("SELECT @@SESSION.sql_mode")[0][0]


def test_binary_key(db, sandbox):
    t = db.describe("uuids")
    db.insert_row(t, {"id": b"\x00\xff\x01\x02", "v": 1})
    key = db.key_of(t, rows(db, t)[0])
    db.update_row(t, key, {"v": 1}, {"v": 2})
    assert len(rows(db, t, where=Filter("id", "contains", "0x00FF"))) == 1
    db.delete_rows(t, [key])
    assert db.count_rows(t) == 0


def test_paging_and_sorting(db, sandbox):
    sandbox.sql(
        "INSERT INTO people (name, nick) VALUES " + ",".join(f"('n{i}','same')" for i in range(250))
    )
    t = db.describe("people")
    pages = [db.fetch_page(t, offset=o, sort="nick", descending=True) for o in (0, 100, 200)]
    assert [len(p.rows) for p in pages] == [100, 100, 50]
    assert [p.has_next for p in pages] == [True, True, False]
    assert len({r[0] for p in pages for r in p.rows}) == 250
    assert rows(db, t, sort="id", descending=True, limit=1)[0][0] == 250
    assert db.count_rows(t) == 250


def test_count_is_capped(db, sandbox, monkeypatch):
    sandbox.sql("INSERT INTO people (name) VALUES ('a'),('b'),('c')")
    monkeypatch.setattr(dbmod, "COUNT_LIMIT", 1)
    assert db.count_rows(db.describe("people")) == 2


def test_filters(db, sandbox):
    sandbox.sql(
        "INSERT INTO people (name, nick, score, joined) VALUES "
        "('a_c','x',1,'2024-01-01'),('abc',NULL,20,'2024-06-01'),('50%','y',3,NULL)"
    )
    t = db.describe("people")

    def names(*args):
        return [r[1] for r in rows(db, t, where=Filter(*args))]

    assert names("name", "contains", "_") == ["a_c"]
    assert names("name", "contains", "%") == ["50%"]
    assert names("score", "contains", "2") == ["abc"]
    assert names("score", "gt", "2.5") == ["abc", "50%"]
    assert names("joined", "lt", "2024-02-01") == ["a_c"]
    assert names("nick", "ne", "x") == ["abc", "50%"]
    assert names("nick", "notnull") == ["a_c", "50%"]
    with pytest.raises(DatabaseError, match="whole number"):
        names("id", "eq", "abc")


def test_grid_shortens_long_text_but_editing_loads_it_all(db, sandbox):
    sandbox.sql("INSERT INTO kinds (id, txt) VALUES (1, REPEAT('é', 5000))")
    t = db.describe("kinds")
    position = [c.name for c in t.columns].index("txt")
    assert len(rows(db, t)[0][position]) == dbmod.PREVIEW_CHARS
    assert len(db.fetch_row(t, (1,))["txt"]) == 5000


def test_dropped_connection(db, sandbox):
    t = db.describe("people")
    sandbox.sql(f"KILL {db._conn.thread_id()}")
    with pytest.raises(ConnectionLost):
        db.insert_row(t, {"name": "a"})
    assert sandbox.sql("SELECT COUNT(*) FROM people") == ((0,),)
    db.insert_row(t, {"name": "b"})  # the next action reconnects
    assert sandbox.sql("SELECT name FROM people") == (("b",),)


def test_idle_connection_is_checked_first(db, sandbox, monkeypatch):
    sandbox.sql(f"KILL {db._conn.thread_id()}")
    monkeypatch.setattr(dbmod, "_IDLE_CHECK_SECONDS", -1)
    assert db.list_tables()


def test_connect_errors(sandbox):
    s = sandbox.settings
    for changed, message in (
        (replace(s, password="wrong"), "user name or password"),
        (replace(s, database="no_such_db"), "doesn't exist"),
        (replace(s, port=1), "Couldn't reach"),
        (replace(s, use_tls=True, ca_file="/no/such/file"), "Couldn't connect"),
    ):
        with pytest.raises(DatabaseError, match=message):
            Database(changed).connect()


def test_tls_rejects_an_untrusted_certificate(sandbox):
    # Test servers have a self-signed certificate or none; neither may be accepted.
    with pytest.raises(DatabaseError):
        Database(replace(sandbox.settings, use_tls=True)).connect()


def test_password_is_not_in_repr(sandbox):
    assert "testpw" not in repr(replace(sandbox.settings, password="testpw"))


def test_demo_script(demo):
    database = Database(demo.settings)
    database.connect()
    names = {t.name for t in database.list_tables()}
    assert names == {"customers", "products", "orders", "order_items", "order_totals"}
    assert database.count_rows(database.describe("order_totals")) == 4
    database.close()
