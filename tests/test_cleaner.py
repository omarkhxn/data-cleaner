"""The sample file was made messy on purpose from a clean one, so there is a right answer to compare with."""
import random
import sys
from pathlib import Path

import pandas as pd
import pytest

HERE = Path(__file__).parent.parent
sys.path.insert(0, str(HERE))
import cleaner as c  # noqa: E402


def table(d: dict) -> pd.DataFrame:
    return pd.DataFrame(d, dtype=object)


def test_messy_file_comes_back_exactly_as_the_right_answer():
    res = c.clean(c.read_file((HERE / "examples/shop_sales_messy.csv").read_bytes(), "x.csv"))
    want = pd.read_csv(HERE / "examples/shop_sales_clean_answer.csv", parse_dates=["Date"])
    got = res.clean.reset_index(drop=True)
    assert len(got) == len(want)
    for col in [x for x in want.columns if x != "Payment"]:
        assert list(got[col]) == list(want[col]), col
    for g, w in zip(got["Payment"], want["Payment"]):       # payment was blanked in places: empty or right, never made up
        assert g is None or g == w
    assert res.summary()["duplicate row removed"] == 12
    assert res.summary()["empty row removed"] == 3


def test_cleaning_twice_changes_nothing():
    res = c.clean(c.read_file((HERE / "examples/shop_sales_messy.csv").read_bytes(), "x.csv"))
    again = c.clean(c.read_file(c.to_csv(res), "x.csv"))
    assert again.changes == []


def test_every_change_is_true():
    raw = c.read_file((HERE / "examples/shop_sales_messy.csv").read_bytes(), "x.csv")
    for ch in c.clean(raw).changes:
        if ch["what"] in ("turned into a number", "date written the same way"):
            assert " ".join(str(raw.at[ch["row"] - 2, ch["column"]]).split()) == ch["before"]


@pytest.mark.parametrize("v,n", [("£1,200.50", 1200.5), ("(40)", -40), ("-£5", -5), ("£ 3", 3), ("1,5", None), ("12abc", None),
                                 ("5%", None), ("1.234,56", None), ("$2,000", 2000), ("", None), ("-", None), (True, None)])
def test_numbers(v, n):  # noqa
    assert c.number(v)[0] == n


def test_phone_numbers_and_codes_keep_their_zeros():
    d = c.clean(table({"Phone": ["02079460018", "07700900123"], "Code": ["00123", "00124"]})).clean
    assert list(d["Phone"]) == ["02079460018", "07700900123"] and list(d["Code"]) == ["00123", "00124"]


def test_codes_that_differ_only_by_a_dash_are_not_merged():
    d = c.clean(table({"Part": ["A-11", "A1-1", "a-11", "A-11"]})).clean
    assert "A1-1" in set(d["Part"])


def test_us_dates_are_seen_and_unclear_ones_are_flagged():
    us = c.clean(table({"D": ["12/25/2026", "01/31/2026", "02/03/2026"], "n": ["a", "b", "c"]}))
    assert [x.strftime("%m-%d") for x in us.clean["D"]] == ["12-25", "01-31", "02-03"]
    mixed = c.clean(table({"D": ["25/12/2026", "01/31/2026", "02/03/2026"], "n": ["a", "b", "c"]}))
    assert any("day/month and some" in k["what"] for k in mixed.checks)
    only = c.clean(table({"D": ["01/02/2026", "03/04/2026"], "n": ["a", "b"]}))
    assert any("could be" in k["what"] for k in only.checks)


def test_impossible_date_and_typo_number_are_left_and_flagged():
    r = c.clean(table({"D": ["01/02/2026"] * 5 + ["31/02/2026"], "N": ["1", "2", "3", "4", "5", "abc"]}))
    assert r.clean["D"].iloc[-1] == "31/02/2026" and r.clean["N"].iloc[-1] == "abc"
    assert sum("Left as it was" in k["what"] for k in r.checks) == 2


def test_close_spellings_are_asked_about_not_changed():
    r = c.clean(table({"City": ["London"] * 5 + ["Londn"], "n": [str(i) for i in range(6)]}))
    assert "Londn" in set(r.clean["City"]) and any("Londn" in k["what"] for k in r.checks)


def test_excel_round_trip_and_formulas_stay_text():
    r = c.clean(table({"A": ["=1+1", "x"], "B": ["1", "2"]}))
    back = c.read_file(c.to_excel(r), "out.xlsx")
    assert back["A"][0] == "=1+1"
    assert c.sheet_names(c.to_excel(r), "out.xlsx") == ["Clean data", "What changed", "Please check"]


@pytest.mark.parametrize("data", [b"", b"   \n", b"a,b\n", b"a\n1\n", b"a,a,\n1,2,3\n", b"a;b\n1;2\n", b"a,b\n1\n1,2\n", "naïve,£\n1,2\n".encode("cp1252")])
def test_odd_files_do_not_crash(data):
    try:
        res = c.clean(c.read_file(data, "x.csv"))
        c.to_excel(res)
        c.to_csv(res)
    except ValueError as e:
        assert "empty" in str(e)


def test_random_junk_never_crashes_and_never_loses_a_row_silently():
    rnd = random.Random(1)
    bits = ["", " ", "n/a", "£5", "5", "-3", "1/2/2026", "2026-01-05", "31/31/2026", "Tea", "TEA", " tea", "\u00a0", "=A1", "007", "1e5", "é", "a,b", None, 3.5, 7]
    for _ in range(300):
        d = pd.DataFrame([[rnd.choice(bits) for _ in range(rnd.randint(1, 5))] for _ in range(rnd.randint(1, 25))], dtype=object)
        r = c.clean(d)
        gone = sum(x["what"] in ("empty row removed", "duplicate row removed") for x in r.changes)
        assert len(r.clean) + gone == r.rows_before
        c.to_excel(r)


def shop():
    return c.clean(c.read_file((HERE / "examples/shop_sales_messy.csv").read_bytes(), "x.csv"))


@pytest.mark.parametrize("q,has", [("How many duplicates were there?", "12 rows"), ("what is missing in payment", "Payment ("), ("what changed in Date?", "date written the same way (311)"),
                                   ("how many rows", "384 rows now, from 399"), ("What should I check?", "missing value"), ("what is the meaning of life", "won't guess"),
                                   ("why is it so messy", "not why"), ("which columns are there", "9 columns")])
def test_questions(q, has):
    assert has in c.ask(shop(), q)


def test_same_table_from_every_kind_of_file():
    want = shop()
    raw = c.read_file((HERE / "examples/shop_sales_messy.csv").read_bytes(), "x.csv")
    import io
    x = io.BytesIO()
    raw.to_excel(x, index=False)
    kinds = {"a.xlsx": x.getvalue(), "a.tsv": raw.to_csv(index=False, sep="\t").encode(), "a.txt": raw.to_csv(index=False, sep="|").encode("utf-16"),
             "a.json": raw.to_json(orient="records").encode(), "b.csv": b"Sales report 2026\n\n" + raw.to_csv(index=False).encode()}
    for name, data in kinds.items():
        got = c.clean(c.read_file(data, name)).clean
        assert got.astype(str).values.tolist() == want.clean.astype(str).values.tolist(), name


def test_row_numbers_match_the_file_when_there_is_a_title():
    r = c.clean(c.read_file(b"My report\n\nShop,City,Total\nA, x ,1\n", "a.csv"))
    assert [k["row"] for k in r.changes] == [4]


def test_a_comma_inside_a_number_is_caught():
    for text in ("Item,Cost\nA,£5\nB,£1,200\n", "Item,Cost,Note\nChair,5,ok\nDesk,1,200,\nLamp,7,ok\n"):
        with pytest.raises(ValueError, match="Row 3 has more columns"):
            c.read_file(text.encode(), "x.csv")
    assert len(c.read_file(b"a,b\n1,2,\n3,4,\n", "x.csv")) == 2          # a spare comma on every row is harmless


# ---- found by an independent review on 22 December: each of these once gave a wrong result without a warning

def test_times_are_kept_and_two_bookings_on_one_day_are_not_copies():
    from datetime import datetime as t
    d = pd.DataFrame({"When": [t(2026, 1, 5, 9), t(2026, 1, 5, 14, 30), t(2026, 1, 6, 10)], "Who": ["Ann", "Ann", "Bob"]}, dtype=object)
    r = c.clean(d)
    assert len(r.clean) == 3 and r.clean["When"].iloc[1].hour == 14 and b"2026-01-05 14:30" in c.to_csv(r)
    assert c.read_file(c.to_excel(r), "o.xlsx")["When"][1].hour == 14


def test_grades_are_not_merged():
    assert list(c.clean(table({"Grade": ["A", "A-", "B", "B-", "A", "B+"], "n": list("abcdef")})).clean["Grade"]) == ["A", "A-", "B", "B-", "A", "B+"]


def test_two_digit_birth_years():
    r = c.clean(table({"Born": ["25/12/85", "14/03/72"], "n": ["a", "b"]}))
    assert [x.year for x in r.clean["Born"]] == [1985, 1972] and any("19xx" in k["what"] for k in r.checks)


def test_mixed_currency_phone_sort_code_and_versions_are_left_alone():
    d = table({"Cost": ["£5", "€5"], "Phone": ["0800 1111", "0845 4647"], "Sort code": ["09-01-28", "09-01-29"], "Section": ["1.1", "1.10"], "Allergies": ["None", "Nuts"]})
    r = c.clean(d)
    assert r.changes == [] and any("currency" in k["what"] for k in r.checks)


def test_total_row_is_pointed_out():
    r = c.clean(table({"Item": ["Tea", "Cup", "Total"], "Shop": ["A", "B", None], "Cost": ["1", "2", "3"]}))
    assert any("total row" in k["what"] and k["rows"] == "4" for k in r.checks)


# ---- second independent review, 22 December

def test_plot_1_1_and_plot_1_10_are_two_plots():
    r = c.clean(table({"Plot": ["1.1", "1.10", "1.2"], "Buyer": ["Smith", "Smith", "Khan"], "Price": ["200", "200", "300"]}))
    assert len(r.clean) == 3 and list(r.clean["Plot"]) == ["1.1", "1.10", "1.2"]
    assert list(c.clean(table({"Price": ["7.5", "7.50"], "n": ["a", "b"]})).clean["Price"]) == [7.5, 7.5]


def test_half_filled_money_columns_and_named_totals_are_pointed_out():
    r = c.clean(table({"Client": list("abcdefgh"), "Amount": ["£100", "£200", "TBC", "TBC", "£50", "£70", "TBC", "£100"]}))
    assert any("can't be added up yet" in k["what"] for k in r.checks)
    r = c.clean(table({"Category": ["Rent", "Food", "Travel", "Total expenses"], "Amount": ["100", "50", "20", "170"]}))
    assert any("total row" in k["what"] for k in r.checks)


@pytest.mark.parametrize("q", ["how many rows are for London?", "what is the total", "how many orders were cash", "average total", "how many rows have a missing payment in London"])
def test_questions_with_a_condition_are_refused(q):
    assert "won't guess" in c.ask(shop(), q) or "can only answer" in c.ask(shop(), q)


def test_titles_above_the_table():
    r = c.clean(c.read_file(b"Period:,March 2026\nPrepared by:,Ann\n\nDate,Store,Total\n2026-03-01, A ,10\n2026-03-02,B,20\n", "x.csv"))
    assert list(r.clean.columns) == ["Date", "Store", "Total"] and r.changes[0]["row"] == 5


# ---- third independent review, 22 December

def test_a_takings_column_called_card_is_money():
    r = c.clean(table({"Day": ["a", "b"], "Card": ["£420.00", "£1,300.50"]}))
    assert list(r.clean["Card"]) == [420.0, 1300.5]
    assert list(c.clean(table({"Card": ["4929123412341234", "4929123412345678"], "n": ["a", "b"]})).clean["Card"])[0] == "4929123412341234"


def test_a_half_date_column_and_empty_rows_and_no_headings():
    r = c.clean(table({"Date": ["13/03/2026", "2026-03-14", "TBC", "30/02/2026"], "Total": ["5", "6", "7", "8"]}))
    assert any("dates and some is not" in k["what"] for k in r.checks) and "TBC" in list(r.clean["Date"])
    r = c.clean(c.read_file(b"Shop,Total\nA,1\n,\nB,2\n,\n", "x.csv"))
    assert c.ask(r, "How many empty rows were there?") == "2 empty rows were removed."
    r = c.clean(c.read_file(b"S-1,Ann,10\nS-2,Bob,20\n", "x.csv"))
    assert len(r.clean) == 2 and any("no headings" in k["what"] for k in r.checks)


def test_card_sales_and_dated_total_rows():
    r = c.clean(table({"Date": ["2026-03-01", "2026-03-02", "2026-03-31"], "Item": ["Tea", "Mug", "Total"], "Card sales": ["1,400", "£20", "1,420"]}))
    assert list(r.clean["Card sales"]) == [1400, 20, 1420] and any("total row" in k["what"] for k in r.checks)


def test_a_note_under_the_table_is_pointed_out():
    r = c.clean(c.read_file(b"Name,Ticket,Town\nAnn,VIP,Leeds\nBob,Free,York\nCat,Free,Leeds\nExported on 4 October 2026,,\n", "x.csv"))
    assert any("note under the table" in k["what"] and k["rows"] == "5" for k in r.checks)


def test_a_list_of_names_is_not_an_id_column():
    """Two people can give the same amount twice, so taking a line out has to be pointed out."""
    lines = "".join(f"Donor {chr(65 + i)},12\n" for i in range(20)) + "Donor C,12\n"
    r = c.clean(c.read_file(("Donor,Amount\n" + lines).encode(), "x.csv"))
    assert len(r.clean) == 20 and any("no ID column" in x["what"] for x in r.checks)


def test_the_quality_report_adds_up():
    res = c.clean(c.read_file((HERE / "examples/shop_sales_messy.csv").read_bytes(), "x.csv"))
    q = {k: (b, a) for k, b, a in c.quality(res)}
    assert q["Rows that were exact copies"] == (12, 0) and q["Empty rows"] == (3, 0) and q["Missing values"] == (27, 25)
    assert res.rows_before - 12 - 3 == len(res.clean) and int(res.clean.isna().sum().sum()) == 25
    page = c.report(res, "<b>May</b>").decode()
    assert "788 fixes made and 15 rows removed. 1 thing needs a person to look at." in page and "<b>May" not in page and "25 missing values" in page
    kept = c.clean(c.read_file((HERE / "examples/shop_sales_messy.csv").read_bytes(), "x.csv"), drop_copies=False)
    assert dict((k, (b, a)) for k, b, a in c.quality(kept))["Rows that were exact copies"] == (12, 12)
    tidy = c.clean(c.read_file(b"A,B\nx,1\ny,2\n", "x.csv"))
    assert all(b == a == 0 for _, b, a in c.quality(tidy)) and "Before and after" not in c.report(tidy).decode()
