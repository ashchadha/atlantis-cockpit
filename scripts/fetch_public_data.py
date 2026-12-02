"""fetch_public_data.py: free public market data for the Atlantis Cockpit dashboard.

Downloads, with no key or login:
  FRED (St. Louis Fed): DGS10, DGS2, T10Y2Y, VIXCLS, BAA10Y, NFCI
  RBA table F2:         FCMYGBAG10D, FCMYGBAG2D (Australian government yields)

Writes one long CSV (source, series_id, name, unit, frequency, date, value),
covering the last YEARS years, to the path given. Display data for the
dashboard only; it feeds no test and no figure on the strategy panels.

Run with:  python3 -I dashboard/fetch_public_data.py OUT.csv
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import sys
import subprocess
import time
from pathlib import Path

YEARS = 2
FRED = [  # id, name, unit, frequency
    ("DGS10", "US 10-year Treasury yield", "%", "Daily"),
    ("DGS2", "US 2-year Treasury yield", "%", "Daily"),
    ("T10Y2Y", "US 10y minus 2y", "% points", "Daily"),
    ("VIXCLS", "VIX", "index", "Daily"),
    ("BAA10Y", "Baa corporate minus 10y Treasury", "% points", "Daily"),
    ("NFCI", "Chicago Fed financial conditions (NFCI)", "index", "Weekly"),
]
RBA = [  # column in F2, id, name
    (4, "FCMYGBAG10D", "AU 10-year government yield"),
    (1, "FCMYGBAG2D", "AU 2-year government yield"),
]
RBA_URL = "https://www.rba.gov.au/statistics/tables/csv/f2-data.csv"


def get(url: str, tries: int = 3) -> str:
    for i in range(tries):
        try:
            # curl, because FRED stalls Python's default HTTP client
            out = subprocess.run(["curl", "-sSf", "-m", "60", url], capture_output=True, check=True).stdout
            return out.decode("utf-8-sig")
        except subprocess.CalledProcessError:
            if i == tries - 1:
                raise
            time.sleep(5 * (i + 1))
    raise RuntimeError("unreachable")


def fred(start: dt.date):
    for sid, name, unit, freq in FRED:
        text = get(f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={sid}&cosd={start.isoformat()}")
        rows = list(csv.reader(io.StringIO(text)))
        if not rows or rows[0][-1] != sid:
            raise SystemExit(f"FRED {sid}: unexpected header {rows[:1]}")
        for date, val in rows[1:]:
            if val not in ("", "."):
                yield ("FRED", sid, name, unit, freq, date, float(val))


def rba(start: dt.date):
    rows = list(csv.reader(io.StringIO(get(RBA_URL))))
    ids = next(r for r in rows if r and r[0] == "Series ID")
    for col, sid, name in RBA:
        if ids[col] != sid:
            raise SystemExit(f"RBA F2: column {col} is {ids[col]}, expected {sid}")
    for r in rows:
        if not r or not r[0][:1].isdigit():
            continue
        try:
            d = dt.datetime.strptime(r[0], "%d-%b-%Y").date()
        except ValueError:
            continue
        if d < start:
            continue
        for col, sid, name in RBA:
            if col < len(r) and r[col].strip():
                yield ("RBA", sid, name, "%", "Daily", d.isoformat(), float(r[col]))


def main(out: Path) -> None:
    start = dt.date.today() - dt.timedelta(days=365 * YEARS)
    rows = sorted(list(fred(start)) + list(rba(start)), key=lambda r: (r[1], r[5]))
    if not rows:
        raise SystemExit("No rows downloaded")
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["source", "series_id", "name", "unit", "frequency", "date", "value"])
        w.writerows(rows)
    latest = {}
    for r in rows:
        latest[r[1]] = r[5]
    print(f"{len(rows)} rows -> {out}")
    for sid, d in sorted(latest.items()):
        print(f"  {sid:12s} latest {d}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: fetch_public_data.py OUT.csv")
    main(Path(sys.argv[1]))
