"""make_dummy_data.py: synthetic market data for the Atlantis Cockpit dashboard.

DISPLAY ONLY. Every value is generated from random numbers (fixed seed). The
file copies the column layout of a Bloomberg Data License history response so
the page can later read a real pull with the same code. No value comes from
Bloomberg, and nothing here is a model output or a TY1 test result.

Writes, into the folder given (default ./out):
  dummy_bbg_history.csv  Bloomberg-style rows: 5 identifiers x 500 sessions
  dummy_snapshot.json    the dashboard's headline figures, worked out below
  dummy_series.json      the last 90 sessions of the daily figures
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

SEED = 20261203
SESSIONS = 500
END = "2026-12-02"
CAPITAL_USD = 1_000_000
VOL_TARGET = 10.0                       # % a year
VAR_LIMIT_USD = 31_700
DD_LIMIT = -10.0                        # %
WEIGHTS = {"Trend": 0.6, "Carry": 0.2, "Mean reversion": 0.1, "Quality": 0.1}
COLUMNS = ["DL_REQUEST_ID", "DL_REQUEST_NAME", "DL_SNAPSHOT_START_TIME", "DL_SNAPSHOT_TZ", "IDENTIFIER",
           "RC", "DATE", "PX_OPEN", "PX_HIGH", "PX_LOW", "PX_LAST", "PX_SETTLE", "FUT_CUR_GEN_TICKER"]


def ohlc(rng, last, daily_range):
    """Open, high and low around a close series, with high >= max(open, close)."""
    prev = np.r_[last[0], last[:-1]]
    op = prev + rng.normal(0, daily_range * 0.3, len(last))
    hi = np.maximum(op, last) + np.abs(rng.normal(0, daily_range * 0.4, len(last)))
    lo = np.minimum(op, last) - np.abs(rng.normal(0, daily_range * 0.4, len(last)))
    return op, hi, lo


def contract(dates, root, year_digits=2):
    """Front quarterly contract code, rolling a week before each quarter month ends."""
    codes = []
    for d in dates:
        m = d.month + (1 if d.day > 20 and d.month in (3, 6, 9, 12) else 0)
        q = [3, 6, 9, 12][min(3, (m - 1) // 3)] if m <= 12 else 3
        y = d.year + (1 if m > 12 else 0)
        codes.append(f"{root}{'HMUZ'[[3, 6, 9, 12].index(q)]}{str(y)[-year_digits:]}")
    return codes


def market(rng, dates):
    n = len(dates)
    # US 10-year yield with a slow cycle; TY price moves opposite at ~6.5 points per 1% of yield
    us10 = 4.25 + np.cumsum(rng.normal(0, 0.065, n)) + 0.25 * np.sin(np.arange(n) / 70)
    ty = 112.0 - 6.5 * (us10 - us10[0]) + rng.normal(0, 0.05, n)
    au10 = us10 + 0.15 + np.cumsum(rng.normal(0, 0.02, n))
    xm = 100.0 - au10 + rng.normal(0, 0.004, n)
    vix = np.empty(n)
    vix[0] = 16.0
    for i in range(1, n):
        vix[i] = max(10.0, vix[i - 1] + 0.06 * (16.5 - vix[i - 1]) + rng.normal(0, 0.9))
    return {"TY1 Comdty": (ty, 0.30, contract(dates, "TY")),
            "XM1 Comdty": (xm, 0.05, contract(dates, "XM")),
            "USGG10YR Index": (us10, 0.05, None),
            "GACGB10 Index": (au10, 0.04, None),
            "VIX Index": (vix, 1.0, None)}


def bbg_rows(rng, dates, series):
    out = []
    for ident, (last, rng_w, codes) in series.items():
        op, hi, lo = ohlc(rng, last, rng_w)
        fut = codes is not None
        dp = 3 if fut else 4
        df = pd.DataFrame({
            "DL_REQUEST_ID": "dummy20261203", "DL_REQUEST_NAME": "", "DL_SNAPSHOT_START_TIME": "2026-12-03T00:00:00",
            "DL_SNAPSHOT_TZ": "JST", "IDENTIFIER": ident, "RC": 0, "DATE": dates.strftime("%Y-%m-%d"),
            "PX_OPEN": op.round(dp), "PX_HIGH": hi.round(dp), "PX_LOW": lo.round(dp), "PX_LAST": last.round(dp),
            "PX_SETTLE": last.round(dp) if fut else "", "FUT_CUR_GEN_TICKER": codes if fut else ""})
        out.append(df)
    return pd.concat(out)[COLUMNS]


def sleeves(px: pd.DataFrame) -> pd.DataFrame:
    """Daily return of each sleeve on TY1, positions known at the prior close (no look-ahead)."""
    ty, us10, vix = px["TY1 Comdty"], px["USGG10YR Index"], px["VIX Index"]
    ret = ty.pct_change()
    pos = pd.DataFrame({
        "Trend": np.sign(ty.rolling(20).mean() - ty.rolling(100).mean()),
        "Carry": np.where(us10 > us10.rolling(250, min_periods=60).mean(), 1.0, -1.0),
        "Mean reversion": -np.sign((ty - ty.rolling(5).mean()) / ty.rolling(20).std()),
        "Quality": np.where(vix > 20, 1.0, 0.0),
    }, index=px.index).shift(1)
    return pos.mul(ret, axis=0), pos


def newey_west_t(x: np.ndarray, lag: int = 5) -> float:
    m = x.mean()
    e = x - m
    g = [np.dot(e[k:], e[:len(e) - k]) / len(e) for k in range(lag + 1)]
    var = g[0] + 2 * sum((1 - k / (lag + 1)) * g[k] for k in range(1, lag + 1))
    return float(np.sqrt(len(x)) * m / np.sqrt(var)) if var > 0 else float("nan")


def main(out_dir: Path) -> None:
    rng = np.random.default_rng(SEED)
    dates = pd.bdate_range(end=END, periods=SESSIONS)
    series = market(rng, dates)
    bbg = bbg_rows(rng, dates, series)
    out_dir.mkdir(parents=True, exist_ok=True)
    bbg.to_csv(out_dir / "dummy_bbg_history.csv", index=False)

    px = bbg.pivot(index="DATE", columns="IDENTIFIER", values="PX_LAST").astype(float)
    sl, pos = sleeves(px)
    raw = sum(sl[k] * w for k, w in WEIGHTS.items())
    ewma = raw.ewm(span=60).std() * np.sqrt(252) * 100
    scale = (VOL_TARGET / ewma).clip(0.25, 3).shift(1)
    port = (raw * scale).fillna(0)
    fcast = (port.ewm(span=60).std() * np.sqrt(252) * 100)
    equity = (1 + port).cumprod()
    dd = (equity / equity.cummax() - 1) * 100
    var95 = 1.645 * port.ewm(span=60).std() * CAPITAL_USD
    cost = 0.00002                                  # 0.2 bp a day, so the Sharpe is "after costs"
    net = port - cost
    sharpe = net.rolling(250).mean() / net.rolling(250).std() * np.sqrt(252)

    last = -1
    v, s = float(fcast.iloc[last]), float(scale.iloc[last])
    corr = sl.iloc[-250:].corr()
    vix = float(px["VIX Index"].iloc[last])
    trend_strength = float(abs(px["TY1 Comdty"].rolling(20).mean().iloc[last] / px["TY1 Comdty"].rolling(100).mean().iloc[last] - 1) * 100)
    up = float(pos["Trend"].iloc[last]) > 0
    logits = np.array([0.6 * trend_strength * up, 0.8, 0.6 * trend_strength * (not up), (vix - 18) / 3])
    probs = np.exp(logits) / np.exp(logits).sum() * 100
    probs = np.round(probs).astype(int)
    probs[0] += 100 - probs.sum()

    rows = [("kpi", "vol_forecast", "", round(v, 1), VOL_TARGET), ("kpi", "scaling", "", round(s, 2), ""),
            ("kpi", "drawdown", "", round(float(dd.iloc[last]), 1), DD_LIMIT),
            ("kpi", "var95", "", int(round(float(var95.iloc[last]), -2)), VAR_LIMIT_USD),
            ("kpi", "sharpe_oos", "", round(float(sharpe.iloc[last]), 2), ""),
            ("kpi", "nw_t", "", round(newey_west_t(net.iloc[-250:].to_numpy()), 1), "")]
    rows += [("regime", k, "", int(p), "") for k, p in zip(["Positive trending", "Sideways", "Negative trending", "Stressed"], probs)]
    rows += [("budget", k, "", int(w * 100), "") for k, w in WEIGHTS.items()]
    rows += [("signal", k, "", float(pos[k].iloc[last]), w) for k, w in WEIGHTS.items()]
    rows += [("corr", a, b, round(float(corr.loc[a, b]), 2), "") for a in WEIGHTS for b in WEIGHTS]
    used = {"Volatility target": v / VOL_TARGET * 100, "DV01 concentration": 40 + 50 * abs(float(pos["Trend"].iloc[last])) * 0.8,
            "Gross leverage": s / 3 * 100, "VaR": float(var95.iloc[last]) / VAR_LIMIT_USD * 100,
            "Margin usage": 25 + 10 * s, "Drawdown": float(dd.iloc[last]) / DD_LIMIT * 100}
    rows += [("limit", k, "", int(round(u)), "") for k, u in used.items()]

    code = Path(__file__).read_text()
    meta = [{"label": "make_dummy_data.py", "value": code, "type": "code", "lang": "python"},
            {"label": "Input", "value": "dummy_bbg_history.csv (synthetic, seed %d)" % SEED},
            {"label": "Status", "value": "Synthetic display data. Not Bloomberg data, not a model output, not a test result."}]
    snap = [dict(zip(["panel", "item", "item2", "value", "ref"], r)) for r in rows]
    (out_dir / "dummy_snapshot.json").write_text(json.dumps({"rows": snap, "meta": meta}))
    tail = pd.DataFrame({"date": px.index, "vol_forecast_pct": fcast.round(2).to_numpy(), "drawdown_pct": dd.round(2).to_numpy(),
                         "var95_usd": var95.round(-2).to_numpy(), "sharpe_1y": sharpe.round(2).to_numpy()}).iloc[-90:]
    (out_dir / "dummy_series.json").write_text(json.dumps({"rows": tail.to_dict("records"), "meta": meta}))
    print(pd.DataFrame(snap).to_string())


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else Path("out"))
