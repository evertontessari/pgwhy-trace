# Decisions and assumptions

## Name

- The exact GitHub repository search for `pgwhy in:name` returned `boon4681/pgwhy` and `stephenbreen/pgWhy`.
- Use `pgwhy-trace` as the repository/package name; keep `pgwhy` as the command.
- An exact repository search for `pgwhy-trace in:name` returned no results at implementation time. Search results do not reserve the name or guarantee future availability.

## Alternatives researched

Research performed 2026-12-17:

- [pgAudit](https://github.com/pgaudit/pgaudit): session/object audit records through PostgreSQL logging; an extension implemented in C.
- [pgMemento](https://github.com/pgMemento/pgMemento): PL/pgSQL trigger-based transaction/row history and schema versioning.
- [Bemi](https://github.com/wittech/bemi): PostgreSQL WAL CDC with a worker and application-context integrations.
- [supa_audit](https://github.com/supabase/supa_audit): generic trigger-based table audit; GitHub marks the upstream repository archived.

Differentiator: compact SQL-only installation plus a CLI that renders row changes and trigger nesting, with explicit confidence labels instead of implying that timestamps prove causation.

## Technical decisions

- Store row events in the same transaction as the write. Rollback removes both business and audit rows.
- Use a transaction-local custom GUC stack between the first and last row-level AFTER triggers. Each row opens and closes its own context, preventing batch rows from inheriting one another's parent IDs. Nested writes from user BEFORE triggers remain unlinked rather than receiving guessed parents.
- Capture old/new snapshots in AFTER triggers so the row image includes modifications made by BEFORE triggers.
- Name boundary AFTER triggers to run before/after ordinary row triggers, and reject existing AFTER triggers that sort beyond those boundaries.
- Log eligible trigger names as candidates only. PostgreSQL's trigger API does not expose which enclosing user trigger function issued a nested query to another row trigger.
- Default query capture on to satisfy the requested metadata, while documenting that query text may contain secrets. Operators can disable it independently.
- Apply masking to both JSON snapshots and row keys; accepting that a masked key cannot be used by the CLI avoids storing that sensitive identifier in clear text.
- Use a five-minute same-key/same-application correlation heuristic across transactions and always label it probable. This is not a causal guarantee.
- Retention defaults to 90 days and is purged only when an operator or scheduler calls `pgwhy.purge()`.
- Support one-column CLI lookup initially; record full primary-key JSON for future composite-key support.
- Use PostgreSQL 15 as the demo and CI lower bound; CI also exercises 16 and 17.
- Local Docker Compose uses trust authentication on an unexposed internal network and includes only synthetic demo data.

## Release assumptions / pending verification

- Repository ownership and GitHub release permissions are not inferred from local git identity.
- No benchmark result should be documented until `tests/bench_write.py` has run against a stated server/workload.
- `LAUNCH.md` remains a draft until the demo, test matrix, clean-clone procedure, history scan, CI, and release are actually verified.
