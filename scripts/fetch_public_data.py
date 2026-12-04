"""fetch_public_data.py: free public market data and rules-based regimes for the Atlantis Cockpit.

Downloads, with no key or login, using only the Python standard library:
  FRED (St. Louis Fed): DGS10, DGS2, T10Y2Y, VIXCLS, BAA10Y, NFCI, DFF
  RBA table F2:         FCMYGBAG10D, FCMYGBAG2D (Australian government yields)
  RBA table F1:         FIRMMCRTD (cash rate target)
  NY Fed:               Holston-Laubach-Williams US natural rate (r*), quarterly

Then applies the regime rules below and writes one long CSV
(source, series_id, name, unit, frequency, date, value) covering the last
YEARS years. Rows with source "Rule" are regime labels worked out here.

The regimes are a rules-based classification of each day's state from public
data. They are NOT a forecast, NOT a model output and NOT a TY1 test result.

Rules (definitions agreed with Tano on 26 Nov 2026; exact forms are Wren's
declared defaults, easy to change):
  Monetary policy, US: restrictive (+1) if NFCI is above its 5-year (260-week)
    average AND the fed funds rate (DFF) is above the nominal neutral rate
    (HLW r* + 2% Fed target); accommodative (-1) if both are below; mixed (0)
    otherwise. NFCI counts as known 5 days after its week ends.
  Monetary policy, AU: rate leg only, because there is no free Australian
    financial conditions index. Restrictive (+1) if the cash rate is above the
    nominal neutral rate, accommodative (-1) if below, 0 if equal.
  Trend, 10-year yields (US DGS10, AU FCMYGBAG10D): rising (+1) if the 50-day
    average is above the 100-day, which is above the 200-day; falling (-1) if
    the reverse; sideways (0) otherwise. Averages of trading days.

Run with:  python3 -I scripts/fetch_public_data.py OUT.csv
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
import zipfile
from bisect import bisect_right
from pathlib import Path

YEARS = 2
HISTORY_DAYS = 365 * 7                  # enough for 260 weeks of NFCI and a 200-day average
FED_TARGET = 2.0                        # % : nominal neutral = HLW real r* + this
AU_NEUTRAL_NOMINAL = 3.5                # % : PLACEHOLDER (about 1% real + 2.5% RBA target midpoint); to be nominated
NFCI_LAG_DAYS = 5
FRED = [  # id, name, unit, frequency
    ("DGS10", "US 10-year Treasury yield", "%", "Daily"),
    ("DGS2", "US 2-year Treasury yield", "%", "Daily"),
    ("T10Y2Y", "US 10y minus 2y", "% points", "Daily"),
    ("VIXCLS", "VIX", "index", "Daily"),
    ("BAA10Y", "Baa corporate minus 10y Treasury", "% points", "Daily"),
    ("NFCI", "Chicago Fed financial conditions (NFCI)", "index", "Weekly"),
    ("DFF", "US fed funds rate (effective)", "%", "Daily"),
]
RBA_F2 = ("https://www.rba.gov.au/statistics/tables/csv/f2-data.csv",
          [("FCMYGBAG10D", "AU 10-year government yield"), ("FCMYGBAG2D", "AU 2-year government yield")])
RBA_F1 = ("https://www.rba.gov.au/statistics/tables/csv/f1-data.csv",
          [("FIRMMCRTD", "AU cash rate target")])
HLW_URL = ("https://www.newyorkfed.org/medialibrary/media/research/economists/williams/data/"
           "Holston_Laubach_Williams_current_estimates.xlsx")


def fetch(url: str, tries: int = 3) -> bytes:
    for i in range(tries):
        try:
            # curl, because FRED stalls Python's default HTTP client
            return subprocess.run(["curl", "-sSfL", "-m", "90", url], capture_output=True, check=True).stdout
        except subprocess.CalledProcessError:
            if i == tries - 1:
                raise
            time.sleep(5 * (i + 1))
    raise RuntimeError("unreachable")


def fred(start: dt.date) -> dict:
    out = {}
    for sid, name, unit, freq in FRED:
        text = fetch(f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={sid}&cosd={start.isoformat()}").decode("utf-8-sig")
        rows = list(csv.reader(io.StringIO(text)))
        if not rows or rows[0][-1] != sid:
            raise SystemExit(f"FRED {sid}: unexpected header {rows[:1]}")
        pts = [(dt.date.fromisoformat(d), float(v)) for d, v in rows[1:] if v not in ("", ".")]
        out[sid] = {"source": "FRED", "name": name, "unit": unit, "freq": freq, "pts": pts}
    return out


def rba(table, start: dt.date) -> dict:
    url, wanted = table
    rows = list(csv.reader(io.StringIO(fetch(url).decode("utf-8-sig"))))
    ids = next(r for r in rows if r and r[0] == "Series ID")
    out = {}
    for sid, name in wanted:
        if sid not in ids:
            raise SystemExit(f"RBA {url}: series {sid} not found")
        col = ids.index(sid)
        pts = []
        for r in rows:
            if not r or not r[0][:1].isdigit():
                continue
            try:
                d = dt.datetime.strptime(r[0], "%d-%b-%Y").date()
            except ValueError:
                continue
            if d >= start and col < len(r) and r[col].strip():
                pts.append((d, float(r[col])))
        out[sid] = {"source": "RBA", "name": name, "unit": "%", "freq": "Daily", "pts": sorted(pts)}
    return out


def hlw_us_rstar() -> list:
    """(quarter start date, US real r*) from the NY Fed workbook, parsed with the standard library."""
    z = zipfile.ZipFile(io.BytesIO(fetch(HLW_URL)))
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
          "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships"}
    shared = []
    if "xl/sharedStrings.xml" in z.namelist():
        for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall("m:si", ns):
            shared.append("".join(t.text or "" for t in si.iter(f"{{{ns['m']}}}t")))
    wb = ET.fromstring(z.read("xl/workbook.xml"))
    rels = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
    target = {r.get("Id"): r.get("Target") for r in rels}
    sheet = next(s for s in wb.find("m:sheets", ns) if s.get("name") == "HLW Estimates")
    path = "xl/" + target[sheet.get(f"{{{ns['r']}}}id")].lstrip("/").removeprefix("xl/")
    grid = {}
    for c in ET.fromstring(z.read(path)).iter(f"{{{ns['m']}}}c"):
        v = c.find("m:v", ns)
        if v is None:
            continue
        val = shared[int(v.text)] if c.get("t") == "s" else v.text
        col, row = re.match(r"([A-Z]+)(\d+)", c.get("r")).groups()
        grid[(col, int(row))] = val
    # The r* block's US column sits under the "Natural Rate (r*)" heading, on the row labelled "US".
    head = next(k for k, v in grid.items() if isinstance(v, str) and v.startswith("Natural Rate"))
    us_col = head[0]
    out = []
    for (col, row), val in grid.items():
        if col != "A" or row <= head[1] + 1:
            continue
        try:
            serial = float(val)
            r = float(grid.get((us_col, row), "nan"))
        except (TypeError, ValueError):
            continue
        if r == r:
            out.append((dt.date(1899, 12, 30) + dt.timedelta(days=serial), r))
    if not out:
        raise SystemExit("HLW workbook: no US r* values found")
    return sorted(out)


def asof(pts: list, d: dt.date, lag: int = 0):
    """Latest value known on date d (an observation counts lag days after its date)."""
    i = bisect_right([p[0] + dt.timedelta(days=lag) for p in pts], d)
    return pts[i - 1][1] if i else None


def trend_codes(pts: list) -> list:
    out, vals = [], [v for _, v in pts]
    for i, (d, _) in enumerate(pts):
        if i < 199:
            continue
        m50, m100, m200 = (sum(vals[i - n + 1:i + 1]) / n for n in (50, 100, 200))
        out.append((d, 1 if m50 > m100 > m200 else -1 if m50 < m100 < m200 else 0))
    return out


def regimes(s: dict, rstar: list) -> list:
    rows = []
    nfci = s["NFCI"]["pts"]
    avg = [(nfci[i][0], sum(v for _, v in nfci[i - 259:i + 1]) / 260) for i in range(259, len(nfci))]
    rows += [("Rule", "NFCI_5Y_AVG", "NFCI, 5-year average", "index", "Weekly", d, round(v, 4)) for d, v in avg]
    days = [d for d, _ in s["DGS10"]["pts"]]
    us_neutral = [(d, asof(rstar, d) + FED_TARGET) for d in days if asof(rstar, d) is not None]
    rows += [("Rule", "US_NEUTRAL_NOM", "US nominal neutral rate (HLW r* + 2%)", "%", "Daily", d, round(v, 3)) for d, v in us_neutral]
    for d, neutral in us_neutral:
        f, fa, ff = asof(nfci, d, NFCI_LAG_DAYS), asof(avg, d, NFCI_LAG_DAYS), asof(s["DFF"]["pts"], d)
        if None in (f, fa, ff):
            continue
        tight, high = f > fa, ff > neutral
        code = 1 if tight and high else -1 if (not tight and not high) else 0
        rows.append(("Rule", "REG_US_POLICY", "US monetary policy regime", "code", "Daily", d, code))
    for d, cash in s["FIRMMCRTD"]["pts"]:
        code = 1 if cash > AU_NEUTRAL_NOMINAL else -1 if cash < AU_NEUTRAL_NOMINAL else 0
        rows.append(("Rule", "REG_AU_POLICY", "AU monetary policy regime (rate leg only)", "code", "Daily", d, code))
    rows.append(("Rule", "AU_NEUTRAL_NOM", "AU nominal neutral rate (placeholder)", "%", "Fixed",
                 s["FIRMMCRTD"]["pts"][-1][0], AU_NEUTRAL_NOMINAL))
    for sid, rid, name in (("DGS10", "REG_US10_TREND", "US 10-year yield trend"),
                           ("FCMYGBAG10D", "REG_AU10_TREND", "AU 10-year yield trend")):
        rows += [("Rule", rid, name, "code", "Daily", d, c) for d, c in trend_codes(s[sid]["pts"])]
    return rows


def main(out: Path) -> None:
    today = dt.date.today()
    long_start, start = today - dt.timedelta(days=HISTORY_DAYS), today - dt.timedelta(days=365 * YEARS)
    s = {**fred(long_start), **rba(RBA_F2, long_start), **rba(RBA_F1, long_start)}
    rows = [(x["source"], sid, x["name"], x["unit"], x["freq"], d, v) for sid, x in s.items() for d, v in x["pts"]]
    rows += regimes(s, hlw_us_rstar())
    rows = sorted(((a, b, c, u, f, d.isoformat(), v) for a, b, c, u, f, d, v in rows if d >= start), key=lambda r: (r[1], r[5]))
    if not rows:
        raise SystemExit("No rows downloaded")
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["source", "series_id", "name", "unit", "frequency", "date", "value"])
        w.writerows(rows)
    latest = {}
    for r in rows:
        latest[r[1]] = (r[5], r[6])
    print(f"{len(rows)} rows -> {out}")
    for sid, (d, v) in sorted(latest.items()):
        print(f"  {sid:15s} {d}  {v}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: fetch_public_data.py OUT.csv")
    main(Path(sys.argv[1]))
