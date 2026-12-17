from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import psycopg
import pytest


DSN = os.environ.get("PGWHY_TEST_DSN")
pytestmark = pytest.mark.skipif(not DSN, reason="PGWHY_TEST_DSN is not configured")


@pytest.fixture
def db():
    assert DSN is not None
    with psycopg.connect(DSN, autocommit=True) as conn:
        conn.execute("DROP SCHEMA IF EXISTS pgwhy_test CASCADE")
        conn.execute("CREATE SCHEMA pgwhy_test")
        yield conn
        conn.execute("DROP SCHEMA IF EXISTS pgwhy_test CASCADE")
        conn.execute("DELETE FROM pgwhy.events WHERE schema_name = 'pgwhy_test'")


def install_table_audit(conn: psycopg.Connection, relation: str) -> None:
    conn.execute("SELECT pgwhy.enable_table(%s::regclass)", (relation,))


def test_trigger_cascade_records_parentage_and_trigger_candidates(db) -> None:
    db.execute(
        """
        CREATE TABLE pgwhy_test.orders (
            id integer PRIMARY KEY,
            status text NOT NULL
        );
        CREATE TABLE pgwhy_test.inventory (
            id integer PRIMARY KEY,
            stock integer NOT NULL
        );
        INSERT INTO pgwhy_test.orders VALUES (4812, 'pending');
        INSERT INTO pgwhy_test.inventory VALUES (1, 0);

        CREATE FUNCTION pgwhy_test.reduce_stock()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            UPDATE pgwhy_test.inventory SET stock = stock - 1 WHERE id = 1;
            RETURN NEW;
        END;
        $$;
        CREATE FUNCTION pgwhy_test.cancel_order()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            UPDATE pgwhy_test.orders SET status = 'cancelled' WHERE id = 4812;
            RETURN NEW;
        END;
        $$;
        CREATE TRIGGER trg_reduce_stock
            AFTER UPDATE OF status ON pgwhy_test.orders
            FOR EACH ROW WHEN (NEW.status = 'approved')
            EXECUTE FUNCTION pgwhy_test.reduce_stock();
        CREATE TRIGGER trg_cancel_order
            AFTER UPDATE OF stock ON pgwhy_test.inventory
            FOR EACH ROW WHEN (NEW.stock < 0)
            EXECUTE FUNCTION pgwhy_test.cancel_order();
        """
    )
    install_table_audit(db, "pgwhy_test.orders")
    install_table_audit(db, "pgwhy_test.inventory")

    db.execute("SET application_name = 'pgwhy-integration'")
    db.execute("UPDATE pgwhy_test.orders SET status = 'approved' WHERE id = 4812")

    rows = db.execute(
        """
        SELECT table_name, parent_event_id, event_id, old_data, new_data, trigger_context
        FROM pgwhy.events
        WHERE schema_name = 'pgwhy_test'
        ORDER BY occurred_at, event_id
        """
    ).fetchall()
    updates = [row for row in rows if row[3] is not None]
    root = next(row for row in updates if row[0] == "orders" and row[4]["status"] == "approved")
    nested = next(row for row in updates if row[0] == "inventory")
    final = next(row for row in updates if row[0] == "orders" and row[4]["status"] == "cancelled")
    assert nested[1] == root[2]
    assert final[1] == nested[2]
    assert "trg_reduce_stock" in str(nested[5])
    assert "trg_cancel_order" in str(final[5])
    assert final[4]["status"] == "cancelled"
    assert all(row[5] for row in updates)
    metadata = db.execute(
        """
        SELECT DISTINCT transaction_id, database_user, session_login,
                        application_name, query_text, trigger_depth
        FROM pgwhy.events
        WHERE schema_name = 'pgwhy_test' AND operation = 'UPDATE'
        """
    ).fetchall()
    assert len({str(row[0]) for row in metadata}) == 1
    assert all(row[1:4] == ("pgwhy", "pgwhy", "pgwhy-integration") for row in metadata)
    assert all("UPDATE pgwhy_test.orders SET status" in row[4] for row in metadata)
    assert sorted(row[5] for row in metadata) == [1, 2, 3]


def test_rollback_removes_audit_rows(db) -> None:
    db.execute("CREATE TABLE pgwhy_test.items (id integer PRIMARY KEY, value text)")
    install_table_audit(db, "pgwhy_test.items")
    before = db.execute("SELECT count(*) FROM pgwhy.events").fetchone()[0]

    with psycopg.connect(DSN) as conn:
        with pytest.raises(psycopg.errors.DivisionByZero):
            with conn.transaction():
                conn.execute("INSERT INTO pgwhy_test.items VALUES (1, 'temporary')")
                conn.execute("SELECT 1 / 0")

    after = db.execute("SELECT count(*) FROM pgwhy.events").fetchone()[0]
    assert after == before


def test_insert_and_delete_capture_row_snapshots(db) -> None:
    db.execute("CREATE TABLE pgwhy_test.items (id integer PRIMARY KEY, value text)")
    install_table_audit(db, "pgwhy_test.items")

    db.execute("INSERT INTO pgwhy_test.items VALUES (1, 'recorded')")
    db.execute("DELETE FROM pgwhy_test.items WHERE id = 1")

    rows = db.execute(
        """
        SELECT operation, old_data, new_data
        FROM pgwhy.events
        WHERE schema_name = 'pgwhy_test'
        ORDER BY event_id
        """
    ).fetchall()
    assert rows == [
        ("INSERT", None, {"id": 1, "value": "recorded"}),
        ("DELETE", {"id": 1, "value": "recorded"}, None),
    ]


def test_batch_update_captures_each_row_in_one_transaction(db) -> None:
    db.execute("CREATE TABLE pgwhy_test.items (id integer PRIMARY KEY, value integer)")
    db.execute("INSERT INTO pgwhy_test.items SELECT i, 0 FROM generate_series(1, 25) AS i")
    install_table_audit(db, "pgwhy_test.items")

    db.execute("UPDATE pgwhy_test.items SET value = value + 1")
    events = db.execute(
        """
        SELECT count(*), count(DISTINCT transaction_id), count(parent_event_id)
        FROM pgwhy.events
        WHERE schema_name = 'pgwhy_test' AND operation = 'UPDATE'
        """
    ).fetchone()

    assert events == (25, 1, 0)


def test_concurrent_transactions_remain_separate(db) -> None:
    db.execute("CREATE TABLE pgwhy_test.items (id integer PRIMARY KEY, value integer)")
    db.execute("INSERT INTO pgwhy_test.items VALUES (1, 0), (2, 0)")
    install_table_audit(db, "pgwhy_test.items")
    barrier = Barrier(2)

    def update(row_id: int) -> None:
        with psycopg.connect(DSN) as conn:
            with conn.transaction():
                barrier.wait(timeout=10)
                conn.execute(
                    "UPDATE pgwhy_test.items SET value = value + 1 WHERE id = %s",
                    (row_id,),
                )

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(update, (1, 2)))

    rows = db.execute(
        """
        SELECT transaction_id, parent_event_id
        FROM pgwhy.events
        WHERE schema_name = 'pgwhy_test' AND operation = 'UPDATE'
        """
    ).fetchall()
    assert len(rows) == 2
    assert len({str(row[0]) for row in rows}) == 2
    assert all(row[1] is None for row in rows)


def test_masked_columns_are_absent_from_history(db) -> None:
    db.execute("CREATE TABLE pgwhy_test.customers (id integer PRIMARY KEY, email text)")
    db.execute("SELECT pgwhy.mask_column('pgwhy_test.customers'::regclass, 'email')")
    install_table_audit(db, "pgwhy_test.customers")
    db.execute("INSERT INTO pgwhy_test.customers VALUES (1, 'private@example.test')")
    db.execute("UPDATE pgwhy_test.customers SET email = 'changed@example.test' WHERE id = 1")

    rows = db.execute(
        """
        SELECT old_data, new_data, old_key, new_key
        FROM pgwhy.events
        WHERE schema_name = 'pgwhy_test' AND operation = 'UPDATE'
        """
    ).fetchall()
    assert len(rows) == 1
    assert "email" not in rows[0][0]
    assert "email" not in rows[0][1]
    assert "email" not in str(rows[0][2:])
    assert "private@example.test" not in str(rows)
    assert "changed@example.test" not in str(rows)


def test_retention_setting_and_purge(db) -> None:
    db.execute("CREATE TABLE pgwhy_test.items (id integer PRIMARY KEY, value text)")
    install_table_audit(db, "pgwhy_test.items")
    db.execute("INSERT INTO pgwhy_test.items VALUES (1, 'old')")
    with db.transaction():
        db.execute("SAVEPOINT pgwhy_retention_test")
        db.execute(
            """
            UPDATE pgwhy.events
            SET occurred_at = clock_timestamp() - interval '31 days'
            WHERE schema_name = 'pgwhy_test'
            """
        )
        db.execute("SELECT pgwhy.set_retention(interval '30 days')")
        deleted = db.execute("SELECT pgwhy.purge()").fetchone()[0]
        assert deleted >= 1
        assert db.execute(
            "SELECT count(*) FROM pgwhy.events WHERE schema_name = 'pgwhy_test'"
        ).fetchone()[0] == 0
        db.execute("ROLLBACK TO SAVEPOINT pgwhy_retention_test")
        db.execute("RELEASE SAVEPOINT pgwhy_retention_test")

    assert db.execute(
        "SELECT count(*) FROM pgwhy.events WHERE schema_name = 'pgwhy_test'"
    ).fetchone()[0] == 1


def test_enable_does_not_replace_user_trigger_with_reserved_name(db) -> None:
    db.execute("CREATE TABLE pgwhy_test.items (id integer PRIMARY KEY, value text)")
    db.execute(
        """
        CREATE FUNCTION pgwhy_test.keep_trigger()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RETURN NEW;
        END;
        $$;
        CREATE TRIGGER "!pgwhy_open"
            AFTER UPDATE ON pgwhy_test.items
            FOR EACH ROW EXECUTE FUNCTION pgwhy_test.keep_trigger();
        """
    )

    with pytest.raises(psycopg.errors.RaiseException, match="reserved pgwhy trigger name"):
        install_table_audit(db, "pgwhy_test.items")

    trigger = db.execute(
        """
        SELECT t.tgfoid::regprocedure::text
        FROM pg_trigger AS t
        WHERE t.tgrelid = 'pgwhy_test.items'::regclass
          AND t.tgname = '!pgwhy_open'
        """
    ).fetchone()
    assert trigger == ("pgwhy_test.keep_trigger()",)
