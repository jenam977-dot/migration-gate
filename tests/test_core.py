import json, sys
sys.path.insert(0, "src")
from migration_gate.cli import main
from migration_gate.core import analyze_paths, analyze_text, render, statements

def codes(rep): return {f.code for f in rep.findings}

def test_good_expand_passes(tmp_path=None):
    rep = analyze_text(open("examples/good.sql").read(), "good.sql")
    assert rep.verdict == "PASS" and rep.score == 100, render(rep)

def test_bad_blocks_with_core_codes():
    rep = analyze_text(open("examples/bad.sql").read(), "bad.sql")
    assert rep.verdict == "BLOCK" and rep.score < 50
    assert {"MG001","MG002","MG003","MG005","MG007","MG008","MG010","MG011","MG015","MG016"} <= codes(rep)
    assert rep.reversibility < 100 and len(rep.split_plan()) >= 3

def test_semicolon_inside_string_not_split():
    assert len(statements("INSERT INTO t VALUES ('a;b'); SELECT 1;")) == 2

def test_concurrently_in_transaction_flagged():
    rep = analyze_text("BEGIN; CREATE INDEX CONCURRENTLY i ON t(x); COMMIT;")
    assert "MG017" in codes(rep)

def test_bounded_backfill_ok_unbounded_flagged():
    ok = analyze_text("SET lock_timeout='2s'; UPDATE t SET x=1 WHERE id BETWEEN 1 AND 1000;")
    assert "MG010" not in codes(ok)
    bad = analyze_text("UPDATE t SET x=1 WHERE x IS NULL;")
    assert "MG010" in codes(bad)

def test_rename_and_type_narrowing():
    rep = analyze_text("ALTER TABLE t ALTER COLUMN name TYPE varchar(10);")
    assert "MG012" in codes(rep)

def test_formats_and_html_escape():
    rep = analyze_text("DROP TABLE <script>;")
    for fmt in ("table","markdown","html"):
        assert "MG001" in render(rep, fmt)
    assert "<script>" not in render(rep, "html")
    assert json.loads(render(rep, "json"))["verdict"] == "BLOCK"

def test_cli_exit_codes(capsys=None):
    assert main(["scan", "examples/good.sql"]) == 0
    assert main(["scan", "examples/bad.sql"]) == 1
    assert main(["scan", "does-not-exist.sql"]) == 2

def test_require_rollback(tmp_path):
    f = tmp_path / "001.sql"; f.write_text("CREATE TABLE t (id int);")
    assert "MG020" in codes(analyze_paths([str(f)], require_rollback=True))
    (tmp_path / "001.down.sql").write_text("DROP TABLE t;")
    rep = analyze_paths([str(f)], require_rollback=True)
    assert not [x for x in rep.findings if x.code == "MG020"]
