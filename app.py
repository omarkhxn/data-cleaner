"""The screen for the Data Cleaner. All the cleaning rules are in cleaner.py."""
from pathlib import Path

import pandas as pd
import streamlit as st

import cleaner
from readers import TYPES, tidy_headings

EXAMPLE = Path(__file__).parent / "examples" / "shop_sales_messy.csv"
st.set_page_config(page_title="Data Cleaner", page_icon="🧹", layout="centered")
st.title("Data Cleaner")
st.write("Put in a messy spreadsheet. Get back a clean one, and a list of every change.")

file = st.file_uploader("Your file (Excel, CSV, text or JSON)", type=TYPES)
if st.button("Try it with a messy example"):
    st.session_state.example = True
if file:
    st.session_state.example = False
    data, name = file.getvalue(), file.name
elif st.session_state.get("example"):
    data, name = EXAMPLE.read_bytes(), EXAMPLE.name
    st.caption("Example: a made up shop's sales list, made messy on purpose.")
else:
    st.stop()

# every new file starts with nothing answered: a choice made for the last file must not be carried over
if st.session_state.get("seen") != (mark := hash((name, data))):
    st.session_state.seen, st.session_state.turn = mark, st.session_state.get("turn", 0) + 1


def K(key: str) -> str:
    tab = (globals().get("sheet") or "")                    # another sheet of the same workbook starts fresh too
    return key + (f" #{st.session_state.turn}" if st.session_state.turn > 1 else "") + (f" [{tab}]" if tab else "")


try:
    sheets = cleaner.sheet_names(data, name)
    sheet = st.selectbox("Which sheet?", sheets, index=None, placeholder="Choose a sheet", key=K("sheet")) if len(sheets) > 1 else None
    if len(sheets) > 1 and sheet is None:
        st.stop()
    raw = cleaner.read_file(data, name, sheet)
    keep = st.checkbox("Keep rows that are exact copies", key=K("keep"), help="Tick this if the same line can really happen twice.")
    res = cleaner.clean(raw, drop_copies=not keep)
except ValueError as e:
    st.error(str(e))
    st.stop()
except Exception:
    st.error("I couldn't read this file. Open it, save it as .xlsx or .csv, and try again.")
    st.stop()

a, b, c = st.columns(3)
a.metric("Rows", f"{len(res.clean):,}", f"{len(res.clean) - res.rows_before:,} from {res.rows_before:,}" if len(res.clean) != res.rows_before else None, delta_color="off")
b.metric("Fixes made", f"{cleaner.fixes(res):,}")
c.metric("Things to check", f"{len(res.checks):,}")

if not res.changes:
    st.success("This file was already clean. Nothing needed changing.")
else:
    st.write(cleaner.headline(res))
    st.dataframe(pd.DataFrame([q for q in cleaner.quality(res) if q[1] or q[2]], columns=["Problem", "Before", "After"]), hide_index=True, width="stretch")

st.subheader("Ask about your file")
for col, e in zip(st.columns(2) + st.columns(2), cleaner.EXAMPLES):
    if col.button(e, width="stretch"):
        st.session_state[K("q")] = e
q = st.text_input("Your question", key=K("q"), placeholder="What changed in " + str(res.clean.columns[0]) + "?", label_visibility="collapsed")
if q:
    st.info(cleaner.ask(res, q).replace("$", "\\$"))

after, before, changes, checks, about = st.tabs(["Clean data", "Before", "What changed", f"Please check ({len(res.checks)})", "About each column"])
about.dataframe(cleaner.columns(res), hide_index=True, width="stretch")
view = res.clean.head(200).copy()
for col in view.columns:
    if view[col].map(lambda v: isinstance(v, pd.Timestamp)).any():
        view[col] = view[col].map(lambda v: "" if v is None or v is pd.NaT else cleaner.show(v))
    elif view[col].map(lambda v: isinstance(v, str)).any():
        view[col] = view[col].map(lambda v: "" if v is None else str(v))
after.dataframe(view, hide_index=True, width="stretch")
before.dataframe(tidy_headings(raw).head(200).astype(str), hide_index=True, width="stretch")
if len(res.clean) > 200:
    after.caption("Showing the first 200 rows. The download has all of them.")
changes.dataframe(pd.DataFrame(res.changes, columns=["row", "column", "before", "after", "what"]).astype(str), hide_index=True, width="stretch")
if res.checks:
    checks.write("These need a person. Nothing here was changed.")
    checks.dataframe(pd.DataFrame(res.checks, columns=["column", "what", "rows"]), hide_index=True, width="stretch")
else:
    checks.write("Nothing to check.")

stem = Path(name).stem
x, y = st.columns(2)
x.download_button("Download clean Excel file", cleaner.to_excel(res), f"{stem}_clean.xlsx", type="primary", width="stretch")
y.download_button("Download clean CSV", cleaner.to_csv(res), f"{stem}_clean.csv", width="stretch")
st.download_button("Download the one page quality report", cleaner.report(res, f"Data quality report: {stem.replace('_', ' ')}"), f"{stem}_quality_report.html", "text/html", width="stretch")
st.caption("The report is for a manager: what was wrong, what was fixed and what still needs a person.")
st.caption("Made by Omar Khan with AI (Claude). Your file stays on your own computer.")
