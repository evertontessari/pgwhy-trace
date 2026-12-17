# pgwhy-trace

**When a PostgreSQL row has the wrong value, pgwhy-trace shows the recorded changes and trigger nesting that led to it.**

> Captured output from the included demo (PostgreSQL 15):
>
> ```text
> └─ demo.orders UPDATE: status: "pending" -> "approved" (at 20:02:16, depth 1, tx 764, db user pgwhy, session pgwhy, app psql)
>    └─ demo.inventory UPDATE: available: 0 -> -1 (at 20:02:16, depth 2, tx 764, db user pgwhy, session pgwhy, app psql)
>          └─ probable trigger candidate(s) on parent: trg_reduce_inventory
>       └─ demo.orders UPDATE: status: "approved" -> "cancelled" (at 20:02:16, depth 3, tx 764, db user pgwhy, session pgwhy, app psql)
>             └─ probable trigger candidate(s) on parent: trg_cancel_unavailable_order
> ```

## Install in three lines

```sh
git clone https://github.com/evertontessari/pgwhy-trace.git
cd pgwhy-trace && python -m pip install .
psql "$PGWHY_DSN" -v ON_ERROR_STOP=1 -f sql/pgwhy.sql
```

Enable row history on tables with a primary key:

```sql
SELECT pgwhy.enable_table('public.orders'::regclass);
```

Then inspect a field change:

```sh
PGWHY_DSN="postgresql://..." pgwhy orders 4812 status
PGWHY_DSN="postgresql://..." pgwhy --format mermaid orders 4812 status
PGWHY_DSN="postgresql://..." pgwhy --show-query orders 4812 status
```

By default, the CLI searches the `id` primary-key column. Use `--key-column` for a different single-column key. Composite keys are captured, but the MVP CLI does not yet accept composite-key lookup.

## Try the demo

Docker Compose starts an isolated PostgreSQL 15 database, seeds a trigger chain, and prints the investigation command:

```sh
docker compose up --build
docker compose run --rm cli orders 4812 status
docker compose run --rm cli --format mermaid orders 4812 status
```

The demo database is internal to the Compose network, uses trust authentication only inside that isolated network, and is disposable. Reset it with `docker compose down -v`.

## What is and is not causal evidence

- Each captured row event stores old/new values, `xid8` transaction ID, database/session users, `application_name`, query text, trigger depth, row identity, and a trigger-context stack.
- Nested audited row changes in the same live trigger path get a `parent_event_id`. This proves that the nested change occurred while that parent row's trigger invocation was active; it does **not** prove which individual trigger function issued the nested SQL.
- The direct nesting stack surrounds row-level `AFTER` triggers. Nested SQL issued from user `BEFORE` triggers is captured with its depth but remains a separate root, not a guessed child.
- The context lists eligible user-trigger names on the parent row as **candidates**, never as established causes. The CLI labels these candidates as probable.
- Cross-transaction links are marked **PROBABLE** and are emitted only for the same row key, identical non-empty `application_name`, and events within five minutes. This is a heuristic, not proof; it can miss real relationships and can report coincidental ones.
- A transaction rollback also rolls back its audit records. This is intentional and tested.

## Privacy, retention, and removal

Mask columns before enabling writes to an audited table:

```sql
SELECT pgwhy.mask_column('public.customers'::regclass, 'email');
```

Masked fields are omitted from old/new snapshots and row keys. If a masked column is part of the key, lookup by that value is not available. Query text is captured by default and may itself contain sensitive literals; turn it off if that risk is unacceptable. The CLI omits raw SQL unless `--show-query` is passed:

```sql
UPDATE pgwhy.settings SET capture_query = false WHERE singleton;
```

Retention defaults to 90 days. Set a different interval and run the purge command periodically (pgwhy does not install a scheduler):

```sql
SELECT pgwhy.set_retention(interval '30 days');
```

```sh
pgwhy purge
```

Remove triggers, functions, configuration, and history with:

```sh
psql "$PGWHY_DSN" -v ON_ERROR_STOP=1 -f sql/uninstall.sql
```

Uninstallation permanently deletes all pgwhy history.

The install is owned by the role that ran the SQL script; PUBLIC receives no access to the audit schema. A separate CLI reader needs `USAGE` on `pgwhy` and `SELECT` on `pgwhy.events`. Run retention purges as an owner/operator role.

## Alternatives

| Project | Approach | Difference |
| --- | --- | --- |
| [pgAudit](https://github.com/pgaudit/pgaudit) | Session/object auditing to PostgreSQL server logs | Statement-oriented, requires a C extension, and does not provide row old/new snapshots or trigger nesting trees. |
| [pgMemento](https://github.com/pgMemento/pgMemento) | PL/pgSQL triggers, transaction history, and schema versioning | Stronger historical restoration/schema-versioning scope; pgwhy focuses on a compact CLI explanation of trigger context. |
| [Bemi](https://github.com/wittech/bemi) | WAL-based CDC with a worker and optional application context | Broader CDC/time-travel pipeline with additional components rather than a single SQL install and trigger-local context. |
| [supa_audit](https://github.com/supabase/supa_audit) | Generic trigger-based row auditing | Provides table history; its upstream repository is archived and it does not target causal trigger-tree output. |

## Limitations

- PostgreSQL 15+ only; row-level `INSERT`, `UPDATE`, and `DELETE` only. `TRUNCATE`, DDL, and changes made while triggers are disabled are not captured.
- Audited tables need a primary key. The current CLI lookup supports one key column (default `id`), not composite-key arguments.
- Trigger names are candidates, not definitive attribution. PostgreSQL does not expose a general API that tells an unrelated nested statement which specific user trigger function issued it.
- Nested writes issued from user `BEFORE` triggers have no direct parent edge in this MVP. Their row state and trigger depth are still recorded.
- Deferred constraint-trigger work can occur after the immediate trigger stack has unwound; it may appear as a separate root event.
- Audit writes run in the same transaction and add write amplification, WAL, index, and storage costs. Measure with `python tests/bench_write.py --rows 100000` against your own database; no universal overhead number is claimed.
- Query text can contain sensitive data. Masking applies to row snapshots and keys, not arbitrary SQL text.
- The audit schema is not tamper-proof against database owners or superusers. Restrict access to history and protect backups accordingly.
- DML performed by the installation owner is recorded with that database identity; end-user identity requires application roles or application-provided context.

### Measured benchmark example

One five-round run on PostgreSQL 15.20 (`postgres:15-alpine`) in Docker Desktop on a Windows host with an Intel Core i5-14500 (20 logical CPUs; Docker configured with 20 CPUs and 15.5 GiB RAM) copied 10,000 rows with a 100-byte payload per transaction: baseline median **0.017 s**, audited median **2.882 s**, measured overhead **16,901.7%** relative to the very fast baseline. This is a single local measurement, not a general performance claim; the script prints the actual result for each run.

## Development

```sh
python -m pip install -e ".[test]"
docker compose up --build
docker compose --profile test run --rm tests
```

The integration suite covers nested trigger changes, rollback, bulk updates, masked values, and concurrent transactions. The benchmark reports measurements from the database it actually runs against.

## License

MIT. See [LICENSE](LICENSE).
