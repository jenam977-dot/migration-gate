# Migration Gate

**Will this database migration break old code, lock production, or trap you without a rollback?**

Disclosure: I built this tool. It is deterministic, zero-dependency, offline, and **never connects to a database or executes SQL** — it reads migration files and judges them the way a senior reviewer would before a rolling deploy.

As a GitHub Action:

```yaml
- uses: actions/checkout@v4
- uses: jenam977-dot/migration-gate@v0.2.0
  with:
    paths: migrations/
    fail-on: high
    require-rollback: "true"
```

Or directly:

```bash
pip install migration-gate
migration-gate scan migrations/
migration-gate scan db/migrate/20261227_change_users.sql --format markdown
migration-gate scan migrations/ --require-rollback --fail-on high --min-score 70
```

## Why

During a rolling deploy, old and new code run **simultaneously** against one schema. A migration is safe only if both versions survive it — the expand → migrate → contract (parallel change) pattern. Most migration outages are coordination failures, not syntax errors: rename/drop in the same release that stops using a column, `NOT NULL` before backfill, an index build locking writes, a foreign key validating under lock, one unbounded backfill transaction, DDL queueing behind a long transaction with no `lock_timeout`.

Migration Gate classifies every statement by **phase** (expand / migrate / contract / danger), **lock risk**, **old-code safety** and **reversibility**, scores the migration 0–100, gives a **PASS / REVIEW / BLOCK** verdict, and generates an ordered **safer split plan**.

## Example

Sample output (`migration-gate scan examples/bad.sql`, trimmed):

```text
Migration Gate: BLOCK  score 0/100 (F)  reversibility 0/100  statements 9  phases {'expand': 4, 'contract': 3, 'migrate': 1, 'danger': 3}
[CRITICAL] MG002 DROP COLUMN breaks old code (examples/bad.sql:4) phase=contract lock=high
           Old instances still selecting/writing this column will error the moment it disappears.
           Fix: Stop using it in code first, soak one full release, then drop (expand/contract).
[CRITICAL] MG011 DELETE without WHERE (examples/bad.sql:8) phase=danger lock=high
           Deletes every row in the table.
           Fix: Add a precise WHERE, batch it, and snapshot first.
```

`examples/bad.sql` (add NOT NULL + rename + drop + unique index + FK + unbounded update + delete-all + drop table + disable RLS in one release) → **BLOCK**, with a split plan. `examples/good.sql` (nullable add, `CREATE INDEX CONCURRENTLY`, FK `NOT VALID`, lock/statement timeouts) → **PASS 100/100**.

## Rules

| Code | Catches |
|---|---|
| MG001–MG004 | DROP TABLE / DROP COLUMN / RENAME / TRUNCATE — irreversible, breaks old code |
| MG005–MG006 | ADD COLUMN NOT NULL without default; SET NOT NULL before proven backfill |
| MG007 | CREATE INDEX without CONCURRENTLY (unique = high) |
| MG008–MG009 | FK / CHECK added without NOT VALID |
| MG010–MG011 | Unbounded UPDATE backfill; DELETE without WHERE |
| MG012 | Column type change / narrowing cast (rewrite + data loss) |
| MG013 | Volatile DEFAULT that may rewrite the table |
| MG014 | Dropping constraints/indexes that are safety nets |
| MG015 | Disabling RLS, dropping policies, GRANT to PUBLIC |
| MG016 | Risky DDL with no lock_timeout guard |
| MG017 | CONCURRENTLY inside a transaction (errors mid-deploy) |
| MG018 | Expand and contract coupled in one migration |
| MG019–MG020 | Oversized migration; missing rollback partner (`--require-rollback`) |

Output: table / JSON / Markdown / self-contained HTML. Exit codes: `0` pass, `1` findings at/above `--fail-on` (default high) or below `--min-score`, `2` error — CI-ready.

## Honest limits

Static analysis of SQL text (Postgres-flavoured, generic SQL understood). It cannot know your table sizes, engine version quirks, or whether a backfill already ran — treat REVIEW findings as "prove it", not "guilty". ORM-generated migrations (Django/Alembic/Rails/Prisma) should be scanned via their generated SQL (`sqlmigrate`, `--sql`, `db:migrate` SQL logs) until native parsers land.

MIT © Manas Jena. Feedback especially welcome: what confused you in the first five minutes, and which rule cried wolf on your real migrations?

## Contributing

Issues and pull requests are welcome. Please include a minimal reproduction
(input file or scenario) for bugs, and a failing test for behaviour changes.

```bash
pip install -e . pytest
python -m pytest -q
```

Keep changes small and deterministic: no network calls in tests, no new
runtime dependencies without discussion, and never print secret values in
reports or test output.
