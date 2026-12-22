"""Fixtures for tests that need a real server.

Set SQLAPP_TEST_HOST, _PORT, _USER and _PASSWORD to a throwaway MySQL or MariaDB
server. Each run creates its own databases and drops only those.
"""

import os
import re
import uuid
from pathlib import Path

import pymysql
import pytest
from pymysql.constants import CLIENT

from sqlapp.db import ConnectionSettings, Database

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
DEMO = Path(__file__).parent.parent / "sample" / "demo.sql"

SCHEMA = r"""
CREATE TABLE people (
  id INT AUTO_INCREMENT PRIMARY KEY, name VARCHAR(50) NOT NULL, nick VARCHAR(50),
  score DECIMAL(8,2) DEFAULT 1.50, joined DATE);
CREATE TABLE pets (
  id INT PRIMARY KEY, owner INT NOT NULL, FOREIGN KEY (owner) REFERENCES people (id));
CREATE TABLE visits (
  id INT PRIMARY KEY, owner INT NOT NULL,
  FOREIGN KEY (owner) REFERENCES people (id) ON DELETE CASCADE);
CREATE TABLE pairs (a INT, b VARCHAR(10), note VARCHAR(20), PRIMARY KEY (a, b));
CREATE TABLE keyless (x INT, y INT UNIQUE);
CREATE TABLE unique_only (code CHAR(4) NOT NULL UNIQUE, v INT);
CREATE TABLE `we``ird 100%% %s` (`the ``id``` INT PRIMARY KEY, `50% off` VARCHAR(20), `a b` INT);
CREATE TABLE isam (id INT PRIMARY KEY, v INT) ENGINE=MyISAM;
CREATE TABLE uuids (id BINARY(4) PRIMARY KEY, v INT);
CREATE TABLE kinds (
  id INT PRIMARY KEY, big BIGINT UNSIGNED, flags BIT(10), f FLOAT, d DOUBLE,
  dt DATETIME, dt3 DATETIME(3), t TIME, y YEAR, e ENUM('a','b''c','d,e'), s SET('x','y','z'),
  js JSON, txt LONGTEXT, bin VARBINARY(8), blb BLOB, short VARCHAR(3),
  twice INT GENERATED ALWAYS AS (id * 2) STORED);
CREATE VIEW people_view AS SELECT id, name FROM people;
"""


class Sandbox:
    """A scratch database plus an independent connection for checking results."""

    def __init__(self, settings, admin):
        self.settings = settings
        self._admin = admin

    def sql(self, statement, args=None):
        with self._admin.cursor() as cursor:
            cursor.execute(statement, args)
            return cursor.fetchall()


def _server():
    host = os.environ.get("SQLAPP_TEST_HOST")
    if not host:
        pytest.skip("SQLAPP_TEST_HOST is not set")
    return dict(
        host=host,
        port=int(os.environ.get("SQLAPP_TEST_PORT", "3306")),
        user=os.environ.get("SQLAPP_TEST_USER", "root"),
        password=os.environ.get("SQLAPP_TEST_PASSWORD", ""),
    )


def _sandbox(script_for):
    server = _server()
    name = f"sqlapp_test_{uuid.uuid4().hex[:10]}"
    admin = pymysql.connect(
        **server, charset="utf8mb4", autocommit=True, client_flag=CLIENT.MULTI_STATEMENTS
    )
    with admin.cursor() as cursor:
        cursor.execute(script_for(name))
        while cursor.nextset():
            pass
    admin.select_db(name)
    return name, Sandbox(ConnectionSettings(database=name, **server), admin), admin


@pytest.fixture
def sandbox():
    name, box, admin = _sandbox(lambda n: f"CREATE DATABASE {n} CHARACTER SET utf8mb4; USE {n}; {SCHEMA}")
    yield box
    with admin.cursor() as cursor:
        cursor.execute(f"DROP DATABASE {name}")
    admin.close()


@pytest.fixture
def demo():
    """The shipped demo script, loaded under a private name."""
    name, box, admin = _sandbox(
        lambda n: re.sub(r"\bsqlapp_demo\b", n, DEMO.read_text(encoding="utf-8"))
    )
    yield box
    with admin.cursor() as cursor:
        cursor.execute(f"DROP DATABASE {name}")
    admin.close()


@pytest.fixture
def db(sandbox):
    database = Database(sandbox.settings)
    database.connect()
    yield database
    database.close()
