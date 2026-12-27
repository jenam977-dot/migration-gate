"""Deterministic database-migration safety analysis.

Never connects to a database and never executes SQL. It classifies each
statement by expand/migrate/contract phase, lock risk, old-code
compatibility and reversibility, then generates a safer split plan.
"""
from __future__ import annotations

import html
import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

SEVERITIES = ["info", "low", "medium", "high", "critical"]
PENALTY = {"critical": 34, "high": 18, "medium": 8, "low": 3, "info": 0}


@dataclass
class Finding:
    code: str
    severity: str
    title: str
    file: str
    line: int
    detail: str
    fix: str
    phase: str = "danger"       # expand | migrate | contract | danger
    lock_risk: str = "low"      # low | medium | high
    reversible: bool = True
    old_code_safe: bool = True


@dataclass
class Report:
    files: list[str] = field(default_factory=list)
    statements: int = 0
    findings: list[Finding] = field(default_factory=list)
    phases: dict = field(default_factory=dict)

    @property
    def score(self) -> int:
        # Diminishing penalties: first critical hurts most, repeats still count.
        total, seen = 0.0, {}
        for f in self.findings:
            n = seen.get(f.code, 0)
            total += PENALTY[f.severity] * (0.55 ** n)
            seen[f.code] = n + 1
        return max(0, round(100 - total))

    @property
    def grade(self) -> str:
        s = self.score
        return "A" if s >= 90 else "B" if s >= 75 else "C" if s >= 60 else "D" if s >= 40 else "F"

    @property
    def verdict(self) -> str:
        if any(f.severity == "critical" for f in self.findings) or self.score < 50:
            return "BLOCK"
        if any(f.severity in ("high", "medium") for f in self.findings):
            return "REVIEW"
        return "PASS"

    @property
    def reversibility(self) -> int:
        if not self.findings:
            return 100
        bad = sum(1 for f in self.findings if not f.reversible)
        return max(0, 100 - bad * 25)

    def counts(self) -> dict:
        c = {s: 0 for s in SEVERITIES}
        for f in self.findings:
            c[f.severity] += 1
        return c

    def split_plan(self) -> list[str]:
        """Ordered expand -> migrate -> contract plan from the findings."""
        steps, codes = [], {f.code for f in self.findings}
        if codes & {"MG001", "MG002", "MG003", "MG004"}:
            steps.append("Release 1 (expand): add the new table/column/index alongside the old one; drop and rename nothing.")
            steps.append("Release 2 (migrate): dual-write old+new, backfill in bounded batches, verify parity counts/checksums.")
            steps.append("Release 3 (contract): only after old code is fully retired and a soak window passes, drop/rename the legacy structure.")
        if "MG005" in codes or "MG006" in codes:
            steps.append("Add columns nullable first, backfill, then set NOT NULL in a later migration.")
        if codes & {"MG007", "MG008", "MG009"}:
            steps.append("Build indexes CONCURRENTLY and add FK/CHECK constraints NOT VALID, then VALIDATE CONSTRAINT separately.")
        if codes & {"MG010", "MG011", "MG012"}:
            steps.append("Bound every backfill/delete with a primary-key range + LIMIT loop and a progress checkpoint; never one unbounded statement.")
        if "MG016" in codes:
            steps.append("Set lock_timeout and statement_timeout at the top of the migration so DDL fails fast instead of queueing traffic.")
        if not steps:
            steps.append("No split needed: this migration is backward-compatible as written.")
        return steps

    def to_dict(self) -> dict:
        return {
            "score": self.score, "grade": self.grade, "verdict": self.verdict,
            "reversibility": self.reversibility, "files": self.files,
            "statements": self.statements, "phases": self.phases,
            "counts": self.counts(), "split_plan": self.split_plan(),
            "findings": [asdict(f) for f in self.findings],
        }


def _strip_comments(text: str) -> str:
    text = re.sub(r"/\*.*?\*/", lambda m: re.sub(r"[^\n]", " ", m.group()), text, flags=re.S)
    return re.sub(r"--[^\n]*", lambda m: " " * len(m.group()), text)


def statements(text: str) -> list[tuple[int, str]]:
    """Split SQL on ';' outside single quotes; return (start_line, stmt)."""
    clean = _strip_comments(text)
    out, buf, in_q, start = [], [], False, 1
    line = 1
    i = 0
    while i < len(clean):
        ch = clean[i]
        if ch == "\n":
            line += 1
        if ch == "'":
            if in_q and i + 1 < len(clean) and clean[i + 1] == "'":
                buf.append("''"); i += 2; continue
            in_q = not in_q
        if ch == ";" and not in_q:
            stmt = "".join(buf).strip()
            if stmt:
                out.append((start, stmt))
            buf = []
            start = line
        else:
            if not "".join(buf).strip() and not ch.isspace():
                start = line
            buf.append(ch)
        i += 1
    stmt = "".join(buf).strip()
    if stmt:
        out.append((start, stmt))
    return out


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip().lower()


def _table(stmt: str) -> str:
    m = re.search(r"(?:alter table|drop table(?: if exists)?|truncate(?: table)?|update|delete from|create (?:unique )?index(?: concurrently)?(?: if not exists)? \S+ on)\s+\"?([\w.]+)\"?", stmt)
    return m.group(1) if m else ""


RULES_DOC = "See README rule table MG001-MG020."


def analyze_text(text: str, filename: str = "<sql>") -> Report:
    rep = Report(files=[filename])
    stmts = statements(text)
    rep.statements = len(stmts)
    norm_all = _norm(_strip_comments(text))
    has_lock_timeout = "lock_timeout" in norm_all
    in_transaction = bool(re.search(r"\b(begin|start transaction)\b", norm_all))
    added_tables, dropped_tables = set(), set()
    risky_ddl = False

    def add(code, sev, title, line, detail, fix, phase="danger",
            lock="low", reversible=True, old_safe=True):
        rep.findings.append(Finding(code, sev, title, filename, line, detail, fix,
                                    phase, lock, reversible, old_safe))
        rep.phases[phase] = rep.phases.get(phase, 0) + 1

    for line, raw in stmts:
        s = _norm(raw)
        tbl = _table(s)

        if re.search(r"\bdrop table\b", s):
            dropped_tables.add(tbl); risky_ddl = True
            add("MG001", "critical", "DROP TABLE is irreversible", line,
                f"Dropping {tbl or 'a table'} destroys data and breaks any old code still running during a rolling deploy.",
                "Contract phase only: rename to *_deprecated first, soak, back up, drop in a later release.",
                "contract", "high", False, False)
        if re.search(r"\bdrop column\b", s):
            risky_ddl = True
            add("MG002", "critical", "DROP COLUMN breaks old code", line,
                "Old instances still selecting/writing this column will error the moment it disappears.",
                "Stop using it in code first, soak one full release, then drop (expand/contract).",
                "contract", "high", False, False)
        if re.search(r"\brename (column|to)\b", s):
            risky_ddl = True
            add("MG003", "high", "RENAME is a breaking change in one step", line,
                "A rename is drop+add to running code: old instances use the old name, new ones the new name, both cannot win.",
                "Add the new name, dual-write/backfill, switch reads, drop the old name later.",
                "contract", "medium", False, False)
        if re.search(r"\btruncate\b", s):
            add("MG004", "critical", "TRUNCATE destroys all rows", line,
                "TRUNCATE is fast because it discards the table contents; there is no row-level undo.",
                "Use bounded DELETE batches with a backup/snapshot if this is truly intended.",
                "danger", "high", False, False)

        m = re.search(r"\badd column\b(.+)", s)
        if m:
            rep.phases["expand"] = rep.phases.get("expand", 0) + 1
            rest = m.group(1)
            if "not null" in rest and "default" not in rest:
                risky_ddl = True
                add("MG005", "high", "ADD COLUMN NOT NULL without DEFAULT", line,
                    "Existing rows violate the constraint, and old code inserting without the column fails.",
                    "Add nullable (or with a safe default), backfill, then SET NOT NULL later.",
                    "expand", "medium", True, False)
            elif re.search(r"default\s+(now\(\)|random\(\)|uuid|gen_random)", rest):
                add("MG013", "medium", "Volatile DEFAULT may rewrite the table", line,
                    "A volatile default can force a full table rewrite under lock on some engines/versions.",
                    "Add nullable, backfill in batches, then set the default for new rows.",
                    "expand", "high", True, True)
        if re.search(r"\bset not null\b", s):
            risky_ddl = True
            add("MG006", "medium", "SET NOT NULL needs a proven backfill", line,
                "Fails if any NULL remains and takes a scan/lock; old code writing NULLs breaks.",
                "Add a CHECK (col IS NOT NULL) NOT VALID, validate, backfill, then set NOT NULL.",
                "migrate", "medium", True, False)

        if re.search(r"\bcreate (unique )?index\b", s) and "concurrently" not in s:
            risky_ddl = True
            uniq = "unique " in s
            add("MG007", "high" if uniq else "medium",
                "CREATE INDEX without CONCURRENTLY locks writes", line,
                "A plain index build blocks writes for its whole duration on a live table"
                + ("; a unique index also fails outright if duplicates exist." if uniq else "."),
                "CREATE INDEX CONCURRENTLY (Postgres) outside a transaction; check duplicates first for unique.",
                "expand", "high", True, True)
        if "concurrently" in s and in_transaction:
            add("MG017", "high", "CONCURRENTLY cannot run inside a transaction", line,
                "CREATE INDEX CONCURRENTLY inside BEGIN...COMMIT errors out mid-deploy.",
                "Run it as its own non-transactional migration step.",
                "expand", "low", True, True)

        if re.search(r"\badd (constraint|foreign key)\b", s) and "foreign key" in s and "not valid" not in s:
            risky_ddl = True
            add("MG008", "high", "Foreign key added without NOT VALID", line,
                "Validating existing rows under lock blocks writes and fails on orphan rows.",
                "ADD CONSTRAINT ... NOT VALID, clean orphans, then VALIDATE CONSTRAINT separately.",
                "expand", "high", True, True)
        if re.search(r"\badd (constraint|check)\b", s) and "check" in s and "not valid" not in s:
            risky_ddl = True
            add("MG009", "medium", "CHECK constraint added without NOT VALID", line,
                "The table is scanned under lock and the migration fails on any violating row.",
                "Add NOT VALID, fix violating rows, then VALIDATE CONSTRAINT.",
                "expand", "medium", True, True)

        if re.match(r"update\s", s) and not re.search(r"\bwhere\b", s):
            add("MG010", "high", "UPDATE without WHERE (unbounded backfill)", line,
                "One giant transaction: long locks, replication lag, no resume if it dies halfway.",
                "Batch by primary-key range with LIMIT, commit per batch, checkpoint progress.",
                "migrate", "high", False, True)
        elif re.match(r"update\s", s) and not re.search(r"\b(limit|id\s*[<>]|between)\b", s):
            add("MG010", "medium", "Backfill UPDATE may be unbounded", line,
                "A WHERE clause alone does not bound the batch; it can still touch millions of rows at once.",
                "Add a key-range/LIMIT batch loop with throttling.",
                "migrate", "medium", False, True)
        if re.match(r"delete\s", s) and not re.search(r"\bwhere\b", s):
            add("MG011", "critical", "DELETE without WHERE", line,
                "Deletes every row in the table.",
                "Add a precise WHERE, batch it, and snapshot first.",
                "danger", "high", False, False)
        if re.search(r"\balter column\b.+\btype\b", s):
            risky_ddl = True
            narrowing = bool(re.search(r"(varchar|char)\s*\(\s*\d+\s*\)|::\s*(int|smallint|varchar)", s))
            add("MG012", "high" if narrowing else "medium",
                "Column type change can rewrite/lose data", line,
                "Type changes often rewrite the table under an exclusive lock; narrowing casts truncate or fail.",
                "Add a new column of the new type, dual-write/backfill, switch, drop old later.",
                "contract", "high", False, False)
        if re.search(r"\bdrop constraint\b|\bdrop index\b", s):
            add("MG014", "medium", "Dropping constraint/index removes a safety net", line,
                "Uniqueness/integrity or query performance can silently degrade for old and new code.",
                "Confirm nothing depends on it; drop in the contract release with monitoring.",
                "contract", "medium", True, True)
        if re.search(r"\b(disable row level security|drop policy|grant all|to public)\b", s):
            add("MG015", "critical", "Security boundary weakened", line,
                "Disabling RLS, dropping a policy, or granting to PUBLIC can expose every tenant's rows.",
                "Keep deny-by-default policies; grant least privilege to a named role.",
                "danger", "low", True, False)
        if re.search(r"\bcreate table\b", s):
            rep.phases["expand"] = rep.phases.get("expand", 0) + 1
            mm = re.search(r"create table(?: if not exists)?\s+\"?([\w.]+)", s)
            if mm:
                added_tables.add(mm.group(1))
        if re.search(r"\badd column\b", s) and re.search(r"\bdrop (column|table)\b", s):
            add("MG018", "high", "Expand and contract in one statement/migration", line,
                "Adding the new and dropping the old together leaves no safe rollback window.",
                "Split into separate expand and contract releases.",
                "danger", "medium", False, False)

    # Whole-file coupling: adds and drops in the same migration.
    if added_tables and dropped_tables:
        add("MG018", "high", "Expand and contract coupled in one migration", 1,
            f"Creates {sorted(added_tables)} and drops {sorted(dropped_tables)} together; rollback after this point is restore-only.",
            "Ship expand first, migrate/backfill, contract in a later release.",
            "danger", "medium", False, False)
    if risky_ddl and not has_lock_timeout:
        add("MG016", "medium", "No lock_timeout guard on risky DDL", 1,
            "DDL waiting on a long transaction queues every query behind it — a fast ALTER becomes an outage.",
            "SET lock_timeout = '2s'; SET statement_timeout = '...'; at the top, retry in a quiet window.",
            "danger", "high", True, True)
    if rep.statements > 25:
        add("MG019", "medium", "Very large migration", 1,
            f"{rep.statements} statements in one migration: hard to review, hard to resume, all-or-nothing failure.",
            "Split by table/phase into small, independently reversible migrations.",
            "danger", "medium", True, True)
    if not stmts:
        add("MG020", "info", "No SQL statements found", 1,
            "Nothing to analyse — check the file is a SQL migration.",
            "Point migration-gate at .sql files or a migrations directory.",
            "expand", "low", True, True)

    order = {s: i for i, s in enumerate(reversed(SEVERITIES))}
    rep.findings.sort(key=lambda f: (order[f.severity], f.line, f.code))
    return rep


def analyze_paths(paths: list[str], require_rollback: bool = False) -> Report:
    files: list[Path] = []
    for p in paths:
        path = Path(p)
        if path.is_dir():
            files += sorted(path.rglob("*.sql"))
        elif path.is_file():
            files.append(path)
        else:
            raise FileNotFoundError(p)
    if not files:
        raise FileNotFoundError("no .sql files found")
    merged = Report()
    for f in files:
        r = analyze_text(f.read_text(encoding="utf-8", errors="replace"), str(f))
        merged.files.append(str(f))
        merged.statements += r.statements
        merged.findings += r.findings
        for k, v in r.phases.items():
            merged.phases[k] = merged.phases.get(k, 0) + v
        if require_rollback and ".down." not in f.name and "rollback" not in f.name:
            down = f.with_name(f.stem + ".down.sql")
            alt = f.parent / "rollback" / f.name
            if not down.exists() and not alt.exists():
                merged.findings.append(Finding(
                    "MG020", "medium", "No rollback (down) migration found", str(f), 1,
                    "Without a rehearsed down migration, recovery is a restore or a hand-written fix under pressure.",
                    f"Add {down.name} (or rollback/{f.name}) and rehearse it on a copy.",
                    "danger", "low", False, True))
    order = {s: i for i, s in enumerate(reversed(SEVERITIES))}
    merged.findings.sort(key=lambda f: (order[f.severity], f.file, f.line, f.code))
    return merged


def render(rep: Report, fmt: str = "table") -> str:
    if fmt == "json":
        return json.dumps(rep.to_dict(), indent=2)
    if fmt == "markdown":
        lines = [f"# Migration Gate: {rep.verdict} — {rep.score}/100 ({rep.grade})",
                 f"Reversibility {rep.reversibility}/100 · {rep.statements} statements · phases {rep.phases}", ""]
        for f in rep.findings:
            lines.append(f"- **{f.severity.upper()} {f.code}** {f.title} (`{f.file}:{f.line}`, {f.phase}, lock {f.lock_risk})")
            lines.append(f"  - {f.detail}")
            lines.append(f"  - Fix: {f.fix}")
        lines += ["", "## Safer split plan"] + [f"{i}. {s}" for i, s in enumerate(rep.split_plan(), 1)]
        return "\n".join(lines)
    if fmt == "html":
        rows = "".join(
            f"<tr><td>{html.escape(f.severity)}</td><td>{f.code}</td><td>{html.escape(f.title)}"
            f"<br><small>{html.escape(f.detail)}<br>Fix: {html.escape(f.fix)}</small></td>"
            f"<td>{html.escape(f.file)}:{f.line}</td><td>{f.phase}</td><td>{f.lock_risk}</td></tr>"
            for f in rep.findings)
        plan = "".join(f"<li>{html.escape(s)}</li>" for s in rep.split_plan())
        return ("<!DOCTYPE html><html><head><meta charset='utf-8'><title>Migration Gate</title>"
                "<style>body{font-family:system-ui;margin:2rem}table{border-collapse:collapse}"
                "td,th{border:1px solid #ccc;padding:.4rem .6rem;text-align:left}</style></head><body>"
                f"<h1>{rep.verdict} — {rep.score}/100 ({rep.grade})</h1>"
                f"<p>Reversibility {rep.reversibility}/100 · {rep.statements} statements</p>"
                f"<table><tr><th>Severity</th><th>Code</th><th>Finding</th><th>Where</th><th>Phase</th><th>Lock</th></tr>{rows}</table>"
                f"<h2>Safer split plan</h2><ol>{plan}</ol></body></html>")
    lines = [f"Migration Gate: {rep.verdict}  score {rep.score}/100 ({rep.grade})  "
             f"reversibility {rep.reversibility}/100  statements {rep.statements}  phases {rep.phases}"]
    for f in rep.findings:
        lines.append(f"[{f.severity.upper():8}] {f.code} {f.title} ({f.file}:{f.line}) phase={f.phase} lock={f.lock_risk}")
        lines.append(f"           {f.detail}")
        lines.append(f"           Fix: {f.fix}")
    lines.append("Safer split plan:")
    lines += [f"  {i}. {s}" for i, s in enumerate(rep.split_plan(), 1)]
    return "\n".join(lines)
