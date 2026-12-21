"""A read on the shared connection must not leave a statement open behind it.

Found 2026-12-21 through the hub mirror's CI (Linux), where
``test_topup.py::TestExclusivity::test_racing_redemptions_credit_once`` failed about four
runs in ten with ``sqlite3.OperationalError: database is locked``, raised at once instead
of after the busy timeout.

``Connection.execute`` steps a SELECT to its first row and leaves the statement open until
its rows run out or the cursor goes away, and the backend kept the cursor of the last
statement. Request threads share the connection, so one thread's SELECT is also open while
another thread runs its write, in the gap between ``execute`` and ``fetchone``. An open
statement is an open read transaction: the connection keeps the snapshot
it started with. When another connection commits in the meantime (the payment store and the
deposit registry use their own), the next write on the shared connection has to turn that
stale read into a write, and SQLite refuses it without waiting: SQLITE_BUSY_SNAPSHOT, or
SQLITE_BUSY while the other writer still holds the lock (a reader that waited for the
writer could never be let in, so the busy timeout does not apply).

Every case below fails with that error when ``execute`` returns the live cursor.
"""

import sqlite3
import threading

import pytest

from aimarket_hub.db_backend import SQLiteBackend, returning_one


@pytest.fixture
def api(tmp_path):
    backend = SQLiteBackend(tmp_path / "hub.db")
    backend.execute("CREATE TABLE t (k INTEGER PRIMARY KEY, v TEXT)")
    backend.execute("INSERT INTO t VALUES (1, 'a'), (2, 'b')")
    backend.commit()
    yield backend
    backend.close()


def _another_connection_commits(api) -> None:
    with api.get_connection() as other:
        other.execute("INSERT INTO t (v) VALUES ('from another connection')")
        other.commit()


def test_a_write_follows_a_read_whose_rows_were_not_all_fetched(api):
    first = api.execute("SELECT k, v FROM t ORDER BY k").fetchone()     # one of two rows
    _another_connection_commits(api)
    api.execute("UPDATE t SET v = 'z' WHERE k = 1")
    api.commit()
    assert first["v"] == "a"
    assert api.execute("SELECT v FROM t WHERE k = 1").fetchone()["v"] == "z"


def test_a_write_lands_between_another_threads_read_and_its_fetch(api):
    # The window the racing redemptions hit: one thread has run TopupStore.get's SELECT and
    # has not fetched its row yet when another claims the quote on the same connection.
    pending = api.execute("SELECT v FROM t WHERE k = 2")
    _another_connection_commits(api)
    won = returning_one(api, "UPDATE t SET v = 'claimed' WHERE k = 2 AND v = 'b' RETURNING k", commit=True)
    assert won is not None and won["k"] == 2
    assert pending.fetchone()["v"] == "b"       # the reader still gets the row it asked for


def test_a_write_follows_a_read_nobody_fetched(api):
    api.execute("SELECT k FROM t")
    _another_connection_commits(api)
    api.execute("INSERT INTO t (v) VALUES ('after')")
    api.commit()
    assert api.execute("SELECT COUNT(*) AS n FROM t").fetchone()["n"] == 4


def test_a_write_waits_for_another_writer_after_a_read(api, tmp_path):
    """With no read left open the write is an ordinary one: it waits for the lock."""
    api.execute("SELECT k FROM t").fetchone()
    other = sqlite3.connect(str(tmp_path / "hub.db"), timeout=5, check_same_thread=False)
    other.execute("BEGIN IMMEDIATE")
    other.execute("INSERT INTO t (v) VALUES ('held')")
    released = threading.Timer(0.3, other.commit)
    released.start()
    try:
        api.execute("UPDATE t SET v = 'waited' WHERE k = 1")
        api.commit()
    finally:
        released.join()
        other.close()
    assert api.execute("SELECT v FROM t WHERE k = 1").fetchone()["v"] == "waited"


def test_the_rows_of_a_read_are_all_there_and_read_once(api):
    cursor = api.execute("SELECT k FROM t ORDER BY k")
    assert cursor.fetchone()["k"] == 1
    assert [r["k"] for r in cursor.fetchmany(5)] == [2]
    assert cursor.fetchone() is None and cursor.fetchall() == []
    assert [r["k"] for r in api.execute("SELECT k FROM t ORDER BY k")] == [1, 2]
    assert [d[0] for d in api.execute("SELECT k, v FROM t").description] == ["k", "v"]
    # The backend's own fetch helpers read the same rows.
    api.execute("SELECT k FROM t ORDER BY k")
    assert api.fetchone() == {"k": 1} and api.fetchall() == [{"k": 2}]


def test_a_write_keeps_its_row_count_and_row_id(api):
    inserted = api.execute("INSERT INTO t (v) VALUES ('c')")
    assert inserted.lastrowid == 3 and inserted.rowcount == 1 and api.rowcount == 1
    changed = api.execute("UPDATE t SET v = 'same'")
    assert changed.rowcount == 3
    claimed = api.execute("UPDATE t SET v = 'r' WHERE k < 3 RETURNING k")
    assert sorted(r["k"] for r in claimed.fetchall()) == [1, 2] and claimed.rowcount == 2
    api.commit()
