"""The SQL finds the same problems as the cleaner."""
import os
import sys
from pathlib import Path

import pytest

duckdb = pytest.importorskip("duckdb")
HERE = Path(__file__).parent.parent
sys.path.insert(0, str(HERE))
import cleaner as c  # noqa: E402


def answers(file):
    here = os.getcwd()
    os.chdir(HERE)
    try:
        text = "\n".join(x for x in (HERE / file).read_text().splitlines() if not x.startswith("--"))
        con, out = duckdb.connect(), []
        for stmt in [x for x in text.split(";") if x.strip()]:
            got = con.execute(stmt).fetchall()
            if not stmt.strip().startswith("CREATE"):
                out.append(got)
        return out
    finally:
        os.chdir(here)


def test_sql_and_cleaner_agree():
    out = answers("sql/checks.sql")
    res = c.clean(c.read_file((HERE / "examples/shop_sales_messy.csv").read_bytes(), "x.csv"))
    n = res.summary()
    assert out[0][0] == (res.rows_before, n["empty row removed"])
    assert sum(times - 1 for _, times in out[1]) == n["duplicate row removed"]
    assert out[2][0][0] == int(res.clean["Payment"].isna().sum())
    assert [r[0] for r in out[3]] == sorted(s.lower() for s in res.clean["Store"].unique())
    assert out[4][0][0] == n["date written the same way"]
    assert 0 < sum(out[5][0]) <= n["turned into a number"]
    assert out[6] == []
