"""Data Cleaner: takes a messy spreadsheet, gives back a clean one and a list of every change.

The rules, in order. Nothing is ever guessed or filled in:
  1. drop rows and columns that are completely empty
  2. trim stray spaces, and treat "n/a", "-", "null" as missing
  3. make spellings match when they differ only by capitals or spaces ("LONDON" -> "London")
  4. turn text numbers into real numbers ("£1,200.50" -> 1200.5)
  5. write every date the same way (YYYY-MM-DD)
  6. remove rows that are exact copies
Anything it is not sure about is left alone and put on the "please check" list for a person.
"""
from __future__ import annotations

import html
import io
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime
from difflib import SequenceMatcher

import pandas as pd

from readers import ID_NAME, BLANKS, NO_HEADINGS, best_spelling, end_notes, looks_like_code, number, printable, read_dates, same_key, total_rows
from readers import read as read_file, sheet_names  # noqa: F401  (the screen uses these)

MOSTLY = 0.8            # a column counts as "numbers" or "dates" when at least 80% of it is


@dataclass
class Result:
    clean: pd.DataFrame
    changes: list[dict] = field(default_factory=list)   # one line per cell or row changed
    checks: list[dict] = field(default_factory=list)    # things for a person to look at
    rows_before: int = 0
    missing_before: int = 0

    def summary(self) -> dict[str, int]:
        return dict(Counter(c["what"] for c in self.changes))


# ---------------------------------------------------------------- small helpers

def is_blank(v) -> bool:
    if v is None or v is pd.NaT or (isinstance(v, float) and v != v):
        return True
    return isinstance(v, str) and v.replace("\u00a0", " ").strip().lower() in BLANKS


def show(v) -> str:
    if v is None:
        return "(empty)"
    if isinstance(v, (datetime, date)):
        return v.strftime("%Y-%m-%d %H:%M" if isinstance(v, datetime) and (v.hour or v.minute or v.second) else "%Y-%m-%d")
    return str(v)


# ---------------------------------------------------------------- the cleaning

def clean(raw: pd.DataFrame, drop_copies: bool = True) -> Result:
    df = raw.copy().astype(object)
    start = raw.attrs.get("first_row", 2)     # so the row numbers match the ones you see in the spreadsheet
    df.index = range(start, len(df) + start)
    res = Result(df, rows_before=len(df))

    def changed(row, col, before, after, what):
        res.changes.append({"row": row, "column": col, "before": show(before), "after": show(after), "what": what})

    def check(col, what, rows=()):
        some = ", ".join(map(str, list(rows)[:8])) + (" ..." if len(rows) > 8 else "")
        res.checks.append({"column": col, "what": what, "rows": some})

    # headings: tidy, never blank, never repeated
    if raw.attrs.get("no_headings"):
        check("(headings)", NO_HEADINGS)
    heads: list[str] = []
    for i, h in enumerate(df.columns):
        name = re.sub(r"\s+", " ", str(h).replace("\u00a0", " ")).strip()
        if not name or name.lower().startswith("unnamed:"):
            name = f"Column {i + 1}"
        base, n = name, 2
        while name in heads:
            name, n = f"{base} ({n})", n + 1
        if name != h:
            changed(start - 1, name, h, name, "heading tidied")
        heads.append(name)
    df.columns = heads

    # 1 and 2: empty cells, stray spaces, then empty rows and columns
    for col in df.columns:
        new = []
        for row, v in df[col].items():
            if is_blank(v):
                if isinstance(v, str) and v.strip():
                    changed(row, col, v, None, "marked as missing")
                new.append(None)
            elif isinstance(v, str) and (t := re.sub(r"[ \u00a0\t]+", " ", printable(v)).strip()) != v:
                changed(row, col, v, t, "extra spaces removed")
                new.append(t)
            else:
                new.append(v)
        df[col] = pd.Series(new, index=df.index, dtype=object)
    for row in df.index[df.isna().all(axis=1)]:
        changed(row, "(whole row)", "empty row", "removed", "empty row removed")
    df = df[~df.isna().all(axis=1)]
    for col in [c for c in df.columns if df[c].isna().all() and c.startswith("Column ")]:
        changed(start - 1, col, "empty column", "removed", "empty column removed")
        df = df.drop(columns=col)

    for col in df.columns:
        have = df[col].dropna()
        if have.empty:
            check(col, "This column is empty.")
            continue
        vals = list(have)
        nums = {r: number(v) for r, v in have.items()}
        good = [r for r, (n, _) in nums.items() if n is not None]
        found = read_dates(vals, col)
        if len(good) >= MOSTLY * len(vals) and not looks_like_code(col, vals):
            signs = {sign for _, sign in nums.values() if sign}
            if len(signs) > 1:
                check(col, f"More than one currency here ({' and '.join(sorted(signs))}). Left as typed, because they can't be added together.")
            else:
                _numbers(df, col, {r: n for r, (n, _) in nums.items()}, changed, check)
        elif len(good) >= .4 * len(vals) and not looks_like_code(col, vals):
            odd = [r for r, (n, _) in nums.items() if n is None]
            check(col, f"Some of this is numbers and some is not, like {have[odd[0]]!r}. Left as typed, so it can't be added up yet.", odd)
        elif .4 * len(vals) <= sum(d is not None for d in found.values) < MOSTLY * len(vals):
            odd = [r for r, d in zip(have.index, found.values) if d is None]
            check(col, f"Some of this is dates and some is not, like {have[odd[0]]!r}. Left as typed.", odd)
        elif sum(d is not None for d in found.values) >= MOSTLY * len(vals):
            _dates(df, col, have, found, changed, check)
        else:
            _spellings(df, col, have, changed, check)

    missing = int(df.isna().sum().sum())
    # 6: exact copies, after cleaning so " Tea" and "tea" copies are seen
    if drop_copies:
        copies = df.index[df.duplicated(keep="first")]
        first = {}                                        # 1 and 1.0 are the same number, so the values are compared, not their text
        keys = {row: tuple("" if v is None or v is pd.NaT or v != v else v for v in vals) for row, vals in zip(df.index, df.values)}
        for row, key in keys.items():
            first.setdefault(key, row)
        for row in copies:
            changed(row, "(whole row)", f"exact copy of row {first[keys[row]]}", "removed", "duplicate row removed")
        df = df.drop(index=copies)
        if len(copies) and (len(df) < 2 or not any(_has_ids(df, c) for c in df.columns)):
            check("(whole row)", f"{len(copies)} exact copies were removed, but this file has no ID column. If the same line can really happen twice, tick 'Keep rows that are exact copies'.", list(copies))
    res.missing_before = missing
    for col in df.columns:
        gone = df.index[df[col].isna()]
        if len(gone):
            check(col, f"{len(gone)} missing value{'s' if len(gone) > 1 else ''}. Left empty, never made up.", gone)
    if notes := end_notes(df):
        check("(whole row)", "This looks like a note under the table, not data. Delete it if so.", [df.index[i] for i in sorted(notes)])
    sums, unsure = total_rows(df)
    if sums or unsure:
        check("(whole row)", "This looks like a total row, not data. If it is, delete it before you add anything up.", [df.index[i] for i in sorted(sums + unsure)])
    res.clean = df
    return res


def _numbers(df, col, nums, changed, check):
    out = df[col].copy()
    typed = {r: df.at[r, col] for r in nums if isinstance(df.at[r, col], str)}
    for r, n in nums.items():
        if n is None:
            continue
        if isinstance(df.at[r, col], str):
            if not re.fullmatch(r"-?\d+(\.\d+)?", df.at[r, col]):      # "12" -> 12 looks the same, so it is not listed
                changed(r, col, df.at[r, col], n, "turned into a number")
            out[r] = n
    df[col] = out
    bad = [r for r, n in nums.items() if n is None]
    if bad:
        check(col, f"Not a number: {', '.join(repr(df.at[r, col]) for r in bad[:4])}. Left as it was.", bad)
    s = pd.Series({r: float(n) for r, n in nums.items() if n is not None})
    if len(s) >= 12:
        q1, q3 = s.quantile([.25, .75])
        odd = s.index[(s > q3 + 5 * (q3 - q1)) | (s < q1 - 5 * (q3 - q1))] if q3 > q1 else []
        if len(odd):
            check(col, f"Looks unusually big or small: {', '.join(f'{s[r]:,.10g}' for r in odd[:4])}. Is it right?", odd)
    dots = [r for r, t in typed.items() if re.fullmatch(r"\D*\d{1,3}\.\d{3}\D*", t)]
    if dots and len(dots) == sum("." in t for t in typed.values()):
        check(col, f"Written like {typed[dots[0]]}. That was read as {show(nums[dots[0]])}. If it means thousands, change it.", dots)
    if (s < 0).any() and (s >= 0).mean() >= MOSTLY:
        check(col, f"{int((s < 0).sum())} negative, the rest are not. Refund or typing mistake?", list(s.index[s < 0]))


def _dates(df, col, have, found, changed, check):
    rows = list(have.index)
    if found.both:
        check(col, "Some dates are day/month and some are month/day. The unclear ones were read as day/month (UK).", [rows[i] for i in found.unclear] or rows)
    elif found.unclear:
        check(col, "These dates could be day/month or month/day. Read as day/month (UK).", [rows[i] for i in found.unclear])
    if found.guessed_century:
        check(col, f"The year has 2 digits. Read as 19xx, like {show(found.values[found.guessed_century[0]])}.", [rows[i] for i in found.guessed_century])
    out, bad = df[col].copy(), []
    for r, v, d in zip(rows, have, found.values):
        if d is None:
            bad.append(r)
            continue
        out[r] = pd.Timestamp(d)
        if isinstance(v, str) and v != show(d):
            changed(r, col, v, d, "date written the same way")
    if bad:
        check(col, f"Not a real date: {', '.join(repr(have[r]) for r in bad[:4])}. Left as it was.", bad)
    df[col] = out


def _has_ids(df: pd.DataFrame, c: str) -> bool:
    """An order number on every line, all different. A list of names is not that: two people can give the same amount twice."""
    return bool(ID_NAME.search(c)) and df[c].notna().all() and df[c].astype(str).is_unique and df[c].astype(str).str.contains(r"\d").all()


def _spellings(df, col, have, changed, check):
    texts = {r: v for r, v in have.items() if isinstance(v, str)}
    groups: dict[str, Counter] = {}
    for v in texts.values():
        groups.setdefault(same_key(v), Counter())[v] += 1
    if len(groups) > max(30, len(texts) * 0.5):          # names, notes, references: not a list of categories
        return

    pick = {k: best_spelling(c) for k, c in groups.items()}
    out = df[col].copy()
    for r, v in texts.items():
        p = pick[same_key(v)]
        if p != v:
            changed(r, col, v, p, "spelling made to match")
            out[r] = p
    df[col] = out
    names = sorted(pick.values(), key=lambda n: -sum(groups[same_key(n)].values()))[:60]
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            if min(len(a), len(b)) >= 5 and not re.search(r"\d", a + b) and SequenceMatcher(None, a.casefold(), b.casefold()).ratio() >= 0.88:
                check(col, f"'{b}' looks close to '{a}'. Same thing? Not changed.", [r for r in texts if out[r] == b])


# ---------------------------------------------------------------- looking at the columns, and questions

def columns(res: Result) -> pd.DataFrame:
    """One line about each column of the clean file."""
    out = []
    for c in res.clean.columns:
        v = res.clean[c].dropna()
        kind = "empty" if v.empty else "date" if v.map(lambda x: isinstance(x, (datetime, date))).mean() >= MOSTLY else \
            "number" if v.map(lambda x: isinstance(x, (int, float))).mean() >= MOSTLY else "text"
        out.append({"Column": c, "Kind": kind, "Filled in": f"{len(v) / max(1, len(res.clean)):.0%}", "Different values": int(v.astype(str).nunique()),
                    "Most common": show(v.astype(str).mode().iloc[0]) if len(v) and kind == "text" else "",
                    "Lowest": show(min(x for x in v if isinstance(x, (int, float)))) if kind == "number" else show(min(x for x in v if isinstance(x, (datetime, date)))) if kind == "date" else "",
                    "Highest": show(max(x for x in v if isinstance(x, (int, float)))) if kind == "number" else show(max(x for x in v if isinstance(x, (datetime, date)))) if kind == "date" else ""})
    return pd.DataFrame(out)


EXAMPLES = ["How many duplicates were there?", "What was fixed?", "What is missing?", "What should I check?"]


KNOWN = set("""a an the is are was were be been there any how many much number of what which who did do does you it i we my this that file data sheet spreadsheet
    in on to for from with and or have has had get got show me tell list give please all every each so now left still before after row rows column columns called names name
    duplicate duplicates duplicated copy copies twice repeated repeats exact same missing blank blanks empty gap gaps value values cells cell filled
    check checked wrong problem problems unsure look at should worry anything something need needs person fix fixed fixes change changed changes clean cleaned done
    made make remove removed delete deleted date dates spelling spellings spelt capital capitals number numbers happened differently different rewritten big""".split())


def ask(res: Result, question: str) -> str:
    """Answers about the cleaning, read straight from the list of changes. One word it does not know and it stops,
    because that word could change the answer ("how many rows are for London?")."""
    sorry = "I can only answer questions about the cleaning. Try: " + " ".join(EXAMPLES)
    q = " " + re.sub(r"[?!.,'\"\u2019]", " ", question.casefold()) + " "
    if not q.strip():
        return sorry
    if re.search(r"\bwhy\b", q):
        return "I can show you what changed, but not why the file was messy. The What changed tab lists every fix."
    col = next((c for c in sorted(res.clean.columns, key=len, reverse=True) if re.search(rf"(?<!\w){re.escape(c.casefold())}(?!\w)", q)), None)
    rest = q.replace(col.casefold(), " ") if col else q
    odd = [w for w in rest.split() if w not in KNOWN]
    if odd:
        extra = " For totals, averages and lists, put the clean file into the Business Dashboard." if re.search(r"total|sum|average|highest|lowest|biggest|best|worst|most|per|by|for", rest) else ""
        return f"I don't know what {', '.join(repr(w) for w in odd[:3])} means here, so I won't guess.{extra} Try: " + " ".join(EXAMPLES)
    changes = [c for c in res.changes if col is None or c["column"] == col]
    where = f" in {col}" if col else ""

    def few(rows):
        return ", ".join(str(r) for r in rows[:10]) + (" and more" if len(rows) > 10 else "")
    if re.search(r"duplicat|cop(y|ies)|twice|repeat|same", rest):
        if col:
            return f"Only whole rows are checked for copies, not {col} on its own."
        d = [c for c in res.changes if c["what"] == "duplicate row removed"]
        return f"{len(d)} rows were exact copies of another row and were removed: rows {few([c['row'] for c in d])}." if d else "No rows were removed as exact copies."
    if re.search(r"(empty|blank) rows?", rest) and not col:
        n = sum(c["what"] == "empty row removed" for c in res.changes)
        return f"{n} empty row{'s were' if n != 1 else ' was'} removed." if n else "There were no empty rows."
    if re.search(r"missing|blank|empty|gaps?\b", rest):
        n = {c: int(res.clean[c].isna().sum()) for c in ([col] if col else res.clean.columns)}
        n = {k: v for k, v in n.items() if v}
        return "Missing values: " + ", ".join(f"{k} ({v})" for k, v in n.items()) + ". They were left empty." if n else f"Nothing is missing{where}."
    if re.search(r"check|wrong|worry|problem|unsure|look at", rest):
        c = [x for x in res.checks if col is None or x["column"] == col]
        return " ".join(f"{x['column']}: {x['what']}" for x in c) if c else f"Nothing needs checking{where}."
    if re.search(r"rows? .*(removed|deleted)|(remove|delete)d? .*rows?", rest) and not col:
        n = Counter(c["what"] for c in res.changes if c["what"] in ("duplicate row removed", "empty row removed"))
        return f"{sum(n.values())} rows were removed: {n['duplicate row removed']} copies and {n['empty row removed']} empty." if n else "No rows were removed."
    if re.search(r"dates?\b", rest) and not col:
        n = sum(c["what"] == "date written the same way" for c in res.changes)
        return f"{n} dates were rewritten so they all look the same, like 2026-03-25."
    if re.search(r"spelling|spelt|capital", rest):
        d = Counter((c["before"], c["after"]) for c in changes if c["what"] == "spelling made to match")
        return "Spellings made to match: " + ", ".join(f"{a} to {b} ({n})" for (a, b), n in d.most_common(6)) + "." if d else f"No spellings needed changing{where}."
    if re.search(r"how many .*rows|number of rows|how big|rows .*(left|now)", rest) and not col:
        return f"{len(res.clean):,} rows now, from {res.rows_before:,} before."
    if re.search(r"how many .*columns|number of columns|(which|what) columns|column names", rest) and not col:
        return f"{len(res.clean.columns)} columns: {', '.join(res.clean.columns)}."
    if re.search(r"fix|chang|clean|done|did|happened|made", rest):
        n = Counter(c["what"] for c in changes)
        return f"Fixes{where}: " + ", ".join(f"{k} ({v})" for k, v in n.most_common()) + "." if n else f"Nothing needed changing{where}."
    return sorry


# ---------------------------------------------------------------- the quality report

def quality(res: Result) -> list[tuple[str, int, int]]:
    """(problem, how many before, how many after). Counted from the list of changes and the clean file, nothing estimated."""
    n = res.summary()
    left = int(res.clean.duplicated().sum()) if len(res.clean) else 0
    return [("Rows that were exact copies", n.get("duplicate row removed", 0) + left, left),
            ("Empty rows", n.get("empty row removed", 0), 0),
            ("Dates written a different way", n.get("date written the same way", 0), 0),
            ("Numbers stored as text", n.get("turned into a number", 0), 0),
            ("Spellings that didn't match", n.get("spelling made to match", 0), 0),
            ("Extra spaces", n.get("extra spaces removed", 0), 0),
            ("Words like n/a used for missing", n.get("marked as missing", 0), 0),
            ("Missing values", res.missing_before, int(res.clean.isna().sum().sum()))]


def fixes(res: Result) -> int:
    """Cells put right. Rows taken out are counted on their own."""
    return sum(v for k, v in res.summary().items() if k not in ("duplicate row removed", "empty row removed"))


def headline(res: Result) -> str:
    """The two sentences a manager reads."""
    cells = fixes(res)
    rows = len(res.changes) - cells
    n = len(res.checks)
    if not res.changes and not n:
        return "This file was already clean. Nothing was changed and nothing needs checking."
    return (f"{cells:,} fix{'es' if cells != 1 else ''} made and {rows:,} row{'s' if rows != 1 else ''} removed. "
            f"{n:,} thing{'s need' if n != 1 else ' needs'} a person to look at." if n else f"{cells:,} fix{'es' if cells != 1 else ''} made and {rows:,} row{'s' if rows != 1 else ''} removed. Nothing is left to check.")


def report(res: Result, title: str = "Data quality report", today: date | None = None) -> bytes:
    """One page for someone who will never open the spreadsheet. Opens in any browser and prints to PDF."""
    e = html.escape
    made = (today or date.today()).strftime("%d %B %Y").lstrip("0")
    rows = "".join(f"<tr><td>{e(k)}</td><td>{b:,}</td><td>{a:,}</td></tr>" for k, b, a in quality(res) if b or a)
    checks = "".join(f"<li><b>{e(str(c['column']))}</b>: {e(c['what'])}{' Rows ' + e(c['rows'].replace(' ...', ' and more')) + '.' if c['rows'] else ''}</li>" for c in res.checks[:12])
    more = f"<p>And {len(res.checks) - 12} more, listed in the Excel file.</p>" if len(res.checks) > 12 else ""
    cols = "".join(f"<tr><td>{e(r['Column'])}</td><td>{e(r['Kind'])}</td><td>{e(r['Filled in'])}</td></tr>" for _, r in columns(res).iterrows())
    css = ("body{font:14px/1.5 system-ui,sans-serif;color:#1c2430;max-width:720px;margin:32px auto;padding:0 20px}h1{font-size:26px;margin:0}h2{font-size:16px;margin:24px 0 6px}"
           ".d{color:#5b6675;margin:2px 0 14px}.big{font-size:17px}table{border-collapse:collapse;width:100%}td,th{text-align:left;padding:5px 8px;border-bottom:1px solid #e3e8ee}"
           "td:not(:first-child),th:not(:first-child){text-align:right;font-variant-numeric:tabular-nums}ul{padding-left:18px}@media print{body{margin:0 auto}}")
    return (f"<!doctype html><html lang='en'><meta charset='utf-8'><title>{e(title)}</title><style>{css}</style><h1>{e(title)}</h1>"
            f"<p class='d'>{res.rows_before:,} rows before, {len(res.clean):,} rows after. Made {made}.</p><p class='big'>{e(headline(res))}</p>"
            + (f"<h2>Before and after</h2><table><tr><th>Problem</th><th>Before</th><th>After</th></tr>{rows}</table>" if rows else "")
            + (f"<h2>What needs a person</h2><ul>{checks}</ul>{more}" if checks else "")
            + f"<h2>How full each column is</h2><table><tr><th>Column</th><th>Kind</th><th>Filled in</th></tr>{cols}</table>"
            "<p class='d'>Missing values are left empty. Nothing was guessed or made up.</p></html>").encode()


# ---------------------------------------------------------------- saving

def to_excel(res: Result) -> bytes:
    """One workbook: the clean data, every change, and what to check."""
    buf = io.BytesIO()
    changes = pd.DataFrame(res.changes, columns=["row", "column", "before", "after", "what"])
    checks = pd.DataFrame(res.checks, columns=["column", "what", "rows"])
    with pd.ExcelWriter(buf, engine="openpyxl", datetime_format="YYYY-MM-DD") as w:
        for name, d in (("Clean data", res.clean), ("What changed", changes), ("Please check", checks)):
            d = d.map(printable).rename(columns=printable)
            d.to_excel(w, sheet_name=name, index=False)
            ws = w.sheets[name]
            ws.freeze_panes = "A2"
            for cells in ws.columns:
                longest = max((len(show(c.value)) for c in cells[:200] if c.value is not None), default=8)
                ws.column_dimensions[cells[0].column_letter].width = min(60, max(10, longest + 2))
                for c in cells:                     # text that starts with "=" stays text; it never runs as a formula
                    if isinstance(c.value, str) and c.value.startswith("="):
                        c.data_type = "s"
                    elif isinstance(c.value, datetime) and (c.value.hour or c.value.minute or c.value.second):
                        c.number_format = "YYYY-MM-DD HH:MM"
    return buf.getvalue()


def to_csv(res: Result) -> bytes:
    return res.clean.map(lambda v: show(v) if isinstance(v, (datetime, date)) and v is not pd.NaT else v).to_csv(index=False).encode("utf-8-sig")
