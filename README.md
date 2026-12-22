# Data Cleaner

**Put in a messy spreadsheet. Get back a clean one, and a list of every change.**

### [Open it and try it](https://omarkhxn.github.io/data-cleaner/)
Press "Try it with a messy example". Nothing to install, and your file is never uploaded anywhere.

![Data Cleaner](docs/screen.png)

## Why I made it
Cleaning takes up a lot of a data analyst's time. This does the first pass and shows its work, so the analyst can spend that time on the answers.

## What it does
- Removes empty rows and exact copies
- Makes spellings match (`LONDON` and `london` become `London`)
- Turns `£1,200.50` into a real number
- Writes every date the same way
- Lists anything it isn't sure about, for a person to check
- Makes a one page data quality report for a manager: what was wrong, what was fixed, what still needs a person
- **SQL:** the same checks written in SQL, in `sql/checks.sql`

It never fills in a missing value and never guesses. You can also ask it questions, like "How many duplicates were there?"

## How I know it works
The test starts with a clean file, makes it messy on purpose, and checks the tool gives back the clean one. The only gaps are values the mess wiped out, which it points out and leaves empty. More tests feed it awkward files: mixed dates, US dates, phone numbers, formulas, odd symbols.

## What it can't do
It can't tell if a value is wrong when it looks right. If someone typed 50 and meant 500, a person has to spot that.

## Made with AI
I made this with Claude, an AI assistant. I chose what it should do, and Claude wrote the code and the tests. AI makes mistakes, so nothing here counts as working until a test says so.

**Files:** `cleaner.py` has the rules, `readers.py` opens the files, `app.py` is the screen. To run it yourself: `pip install -r requirements.txt`, then `streamlit run app.py`. The example shop is made up.
