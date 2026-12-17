# Launch notes — pgwhy-trace

Draft only. Do not publish these claims until the release gates in `DECISIONS.md` have been verified.

- **Problem:** When a PostgreSQL row has the wrong value, pgwhy-trace shows the recorded changes and trigger nesting that led to it.
- **Differentiator:** a one-script PL/pgSQL install and a CLI tree that separates observed same-transaction nesting from probable correlations.
- **Demo:** `docker compose up --build`, then `docker compose run --rm cli orders 4812 status`.
- **Formats:** Unicode causal tree and Mermaid.
- **Scope:** PostgreSQL 15+, row-level INSERT/UPDATE/DELETE; no C extension, dashboard, other databases, or embedded AI.
- **Honest limits:** trigger names are candidates, cross-transaction links are probabilistic, query text may contain sensitive literals, and write overhead must be measured for each workload.
- **License:** MIT.

## Release checklist

- [ ] Run all unit and PostgreSQL integration tests on PostgreSQL 15, 16, and 17.
- [ ] Verify `docker compose up --build` and the CLI from a clean clone.
- [ ] Run and record a real benchmark with database version, hardware, workload, row count, and measured result.
- [ ] Scan tracked files and git history for credentials and real data.
- [ ] Confirm every README promise and the exact installation path.
- [ ] Publish the public GitHub repository only after every gate above passes.
- [ ] Verify CI, create release `v0.1.0`, then finalize these notes.
