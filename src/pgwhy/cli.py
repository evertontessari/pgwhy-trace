from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any

import psycopg

from pgwhy.render import Event, render_mermaid, render_tree


EVENT_COLUMNS = """
    event_id, parent_event_id, transaction_id::text, schema_name::text,
    table_name::text, operation, old_key, new_key, old_data, new_data,
    database_user::text, session_login::text, application_name, query_text,
    trigger_depth, trigger_context, occurred_at
"""


def _parse_value(value: str) -> Any:
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return value


def _event(row: tuple[Any, ...]) -> Event:
    return Event(*row)


def _load_history(
    conn: psycopg.Connection[Any],
    table: str,
    key_column: str,
    key_value: Any,
    field: str,
) -> list[Event]:
    key_json = json.dumps(key_value, ensure_ascii=False)
    rows = conn.execute(
        f"""
        WITH RECURSIVE target AS (
            SELECT e.event_id
            FROM pgwhy.events AS e
            WHERE e.table_oid = to_regclass(%s)::oid
              AND (
                    e.old_key @> jsonb_build_object(%s::text, %s::jsonb)
                    OR e.new_key @> jsonb_build_object(%s::text, %s::jsonb)
              )
              AND (e.old_data -> %s) IS DISTINCT FROM (e.new_data -> %s)
        ),
        history AS (
            SELECT e.*
            FROM pgwhy.events AS e
            JOIN target AS t ON t.event_id = e.event_id
            UNION
            SELECT related.*
            FROM pgwhy.events AS related
            JOIN history AS seen
              ON related.event_id = seen.parent_event_id
              OR related.parent_event_id = seen.event_id
        )
        SELECT {EVENT_COLUMNS}
        FROM history
        ORDER BY occurred_at, event_id
        """,
        (table, key_column, key_json, key_column, key_json, field, field),
    ).fetchall()
    return [_event(row) for row in rows]


def _purge(conn: psycopg.Connection[Any]) -> int:
    row = conn.execute("SELECT pgwhy.purge()").fetchone()
    assert row is not None
    return int(row[0])


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pgwhy",
        description="Explain a PostgreSQL row change with its recorded trigger context.",
    )
    parser.add_argument("--dsn", default=os.environ.get("PGWHY_DSN"))
    parser.add_argument("--format", choices=("tree", "mermaid"), default="tree")
    parser.add_argument("--key-column", default="id")
    parser.add_argument(
        "--show-query",
        action="store_true",
        help="include raw SQL text (which may contain sensitive literals)",
    )
    parser.add_argument("arguments", nargs="*")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if not args.dsn:
        print("pgwhy: set PGWHY_DSN or pass --dsn", file=sys.stderr)
        return 2
    if not args.arguments:
        print("pgwhy: provide TABLE KEY_VALUE COLUMN, or use 'purge'", file=sys.stderr)
        return 2

    try:
        with psycopg.connect(args.dsn) as conn:
            if args.arguments[0] == "purge":
                deleted = _purge(conn)
                print(f"Purged {deleted} event(s) older than configured retention.")
                return 0

            if len(args.arguments) != 3:
                print("pgwhy: expected TABLE KEY_VALUE COLUMN", file=sys.stderr)
                return 2

            table, raw_key, field = args.arguments
            events = _load_history(
                conn,
                table,
                args.key_column,
                _parse_value(raw_key),
                field,
            )
            if args.format == "mermaid":
                print(render_mermaid(events, field, args.show_query))
            else:
                print(render_tree(events, field, args.show_query))
            return 0
    except psycopg.Error as error:
        print(f"pgwhy: database error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
