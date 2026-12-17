from __future__ import annotations

import argparse
import os
from statistics import median
import time
from uuid import uuid4

import psycopg
from psycopg import sql


def measure(
    conn: psycopg.Connection,
    schema: str,
    table: str,
    rows: int,
) -> float:
    started = time.perf_counter()
    with conn.transaction():
        with conn.cursor().copy(
            sql.SQL("COPY {} (id, payload) FROM STDIN").format(
                sql.Identifier(schema, table)
            )
        ) as copy:
            for row_id in range(rows):
                copy.write_row((row_id, "x" * 100))
    return time.perf_counter() - started


def main() -> int:
    parser = argparse.ArgumentParser(description="Measure actual PostgreSQL write overhead.")
    parser.add_argument("--rows", type=int, default=100_000)
    parser.add_argument("--rounds", type=int, default=5)
    args = parser.parse_args()
    dsn = os.environ.get("PGWHY_BENCH_DSN") or os.environ.get("PGWHY_DSN")
    if not dsn:
        parser.error("set PGWHY_BENCH_DSN or PGWHY_DSN")
    if args.rows < 1:
        parser.error("--rows must be positive")
    if args.rounds < 1:
        parser.error("--rounds must be positive")

    schema = f"pgwhy_bench_{uuid4().hex}"
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        relation_oid: int | None = None
        try:
            conn.execute(
                sql.SQL("CREATE TABLE {} (id integer PRIMARY KEY, payload text)").format(
                    sql.Identifier(schema, "baseline")
                )
            )
            conn.execute(
                sql.SQL("CREATE TABLE {} (id integer PRIMARY KEY, payload text)").format(
                    sql.Identifier(schema, "audited")
                )
            )
            conn.execute(
                "SELECT pgwhy.enable_table(%s::regclass)",
                (f"{schema}.audited",),
            )
            relation_oid = conn.execute(
                "SELECT %s::regclass::oid",
                (f"{schema}.audited",),
            ).fetchone()[0]

            baseline_times: list[float] = []
            audited_times: list[float] = []
            for round_number in range(args.rounds):
                conn.execute(
                    sql.SQL("TRUNCATE {}.baseline, {}.audited").format(
                        sql.Identifier(schema),
                        sql.Identifier(schema),
                    )
                )
                conn.execute(
                    "DELETE FROM pgwhy.events WHERE table_oid = %s",
                    (relation_oid,),
                )
                if round_number % 2 == 0:
                    baseline_times.append(measure(conn, schema, "baseline", args.rows))
                    audited_times.append(measure(conn, schema, "audited", args.rows))
                else:
                    audited_times.append(measure(conn, schema, "audited", args.rows))
                    baseline_times.append(measure(conn, schema, "baseline", args.rows))

            baseline = median(baseline_times)
            audited = median(audited_times)
            overhead = ((audited / baseline) - 1) * 100 if baseline else float("inf")
            print(f"rows: {args.rows}")
            print(f"rounds: {args.rounds}")
            print(f"baseline seconds (median): {baseline:.3f}")
            print(f"audited seconds (median): {audited:.3f}")
            print(f"baseline samples: {', '.join(f'{value:.3f}' for value in baseline_times)}")
            print(f"audited samples: {', '.join(f'{value:.3f}' for value in audited_times)}")
            print(f"measured write overhead: {overhead:.1f}%")
            print("These measurements apply only to this database, hardware, and workload.")
        finally:
            if relation_oid is not None:
                conn.execute(
                    "DELETE FROM pgwhy.events WHERE table_oid = %s",
                    (relation_oid,),
                )
            conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
