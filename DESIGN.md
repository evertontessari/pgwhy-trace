# Design

## Goal

Explain a changed PostgreSQL row from evidence stored by the database itself. The unit of proof is an audited row event and its active trigger nesting context, not a reconstruction guessed from timestamps or SQL text.

## Components

1. `sql/pgwhy.sql` installs a `pgwhy` schema, event and policy tables, and PL/pgSQL functions on PostgreSQL 15+. It uses no C extension.
2. `pgwhy.enable_table(regclass)` installs two `AFTER ROW` triggers on tables with a primary key: a context opener ordered before business triggers and a capture trigger ordered after them.
3. The opener allocates an event ID and pushes table, operation, trigger depth, parent event ID, and eligible trigger-name candidates onto a transaction-local custom GUC stack.
4. The capture trigger runs after business triggers, captures the final row image, masks configured columns, inserts the audit event, and pops its context. The event parent foreign key is deferred because nested events may be inserted before their parent event finishes.
5. The Python CLI fetches matching target events and their ancestors/descendants, then renders a Unicode tree or Mermaid graph.

## Event fields

Each event stores the primary-key subset, old/new JSONB snapshots, transaction ID (`xid8`), current database role and original session user, `application_name`, optional query text, trigger depth, captured context stack, and event/transaction timestamps. Audit records share the application transaction, so failed/rolled-back writes leave no audit rows.

Configured masked fields are removed from both snapshots and captured row keys. A masked key cannot be used to find the row. Query text is separately controlled because masking a row column cannot redact arbitrary SQL literals.

## Causality semantics

- **Observed parent/child:** A nested audited row change ran while an instrumented parent row's AFTER-trigger invocation remained on the transaction-local stack. The event IDs connect these changes. This establishes nesting context, not the exact user trigger function responsible.
- **Trigger candidate:** The stack records non-pgwhy row triggers on the parent relation that match its operation. It is not proof that a particular candidate issued the nested statement.
- **Probable cross-transaction edge:** The renderer may connect consecutive root events for the same table/key when their non-empty application names match and timestamps differ by at most five minutes. It always labels this edge `PROBABLE`; it does not assert causality.
- Concurrent transactions are never connected by the trigger stack.

## Ordering assumptions

The context opener uses the quoted trigger name `!pgwhy_open`; the capture trigger uses `~pgwhy_capture`. PostgreSQL orders same-kind triggers by name. `enable_table` refuses existing row-level AFTER triggers that sort outside those boundaries and refuses collisions with either reserved trigger name rather than replacing a user trigger. Creating conflicting triggers afterward can invalidate the ordering assumption; rerun `pgwhy.enable_table` to validate it.

Nested writes performed by user BEFORE triggers are captured but lack a direct parent link because the final AFTER-trigger context has not opened yet. Deferred constraint triggers may fire after the row-trigger context has unwound. Such work can be captured without a direct parent link and must not be presented as proven nested causality. Batch operations use a fresh opener/capture pair per row; no per-row state is accumulated across the statement.

## Retention and lifecycle

Retention is a configurable interval, defaulting to 90 days. `pgwhy.purge()` deletes events older than that interval and should be scheduled by the operator. `sql/uninstall.sql` drops the `pgwhy` schema with `CASCADE`, which removes installed triggers depending on its functions and deletes all history.

## Performance and trust

Each audited row write inserts one audit row plus indexes and performs JSON conversion/masking. This adds WAL and storage overhead; workload-specific results come only from the benchmark script. Audit data is mutable by database owners/superusers and is not a tamper-proof compliance ledger. Restrict read/write access to the schema and secure database backups.
