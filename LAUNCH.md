# pgwhy-trace — launch notes

- **Problem:** When a PostgreSQL row has the wrong value, pgwhy-trace shows the recorded changes and trigger nesting that led to it.
- **Differentiator:** a one-script PL/pgSQL install and a CLI tree that separates observed same-transaction nesting from probable correlations.
- **Demo:** `docker compose up --build`, then `docker compose run --rm cli orders 4812 status`.
- **Formats:** Unicode causal tree and Mermaid.
- **Scope:** PostgreSQL 15+, row-level INSERT/UPDATE/DELETE; no C extension, dashboard, other databases, or embedded AI.
- **Honest limits:** trigger names are candidates, cross-transaction links are probabilistic, query text may contain sensitive literals, and write overhead must be measured for each workload.
- **License:** MIT.

## Verification

- PostgreSQL integration suite: 11 tests passed on PostgreSQL 15, 16, and 17.
- Clean-clone Compose demo, CLI tree, Mermaid export, and test suite verified.
- GitHub Actions matrix passed: [run 50279467630](https://github.com/evertontessari/pgwhy-trace/actions/runs/50279467630).
- Credential-pattern scan found no matches in committed files or commit history.
- Five-round local benchmark: PostgreSQL 15.20, Docker Desktop on Intel Core i5-14500, 10,000 rows with 100-byte payload; baseline median 0.017 s, audited median 2.882 s, measured overhead 16,901.7%. One workload-specific result, not a general performance claim.

## Publication

- Public repository: https://github.com/evertontessari/pgwhy-trace
- Release: [v0.1.0](https://github.com/evertontessari/pgwhy-trace/releases/tag/v0.1.0).
