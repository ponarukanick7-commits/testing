"""The fixed menu of testable rules. Parameters are set in advance and never tuned to results.

signal(df, **params) -> (entry, exit) boolean arrays. Row t may use rows <= t only.
"""
import numpy as np
import pandas as pd


def _sma(s, n):
    return s.rolling(n).mean()


def trend(df, n):
    up = df.close > _sma(df.close, n)
    return up, ~up & _sma(df.close, n).notna()


def breakout(df, n):
    hi = df.high.rolling(n).max().shift(1)
    lo = df.low.rolling(n // 2).min().shift(1)
    return df.close > hi, df.close < lo


def dip(df, n):
    """Pullback of n days inside a long uptrend; exit on recovery."""
    r = np.log(df.close).diff(n)
    z = r / (np.log(df.close).diff().rolling(60).std() * np.sqrt(n))
    return (z < -1.0) & (df.close > _sma(df.close, 200)), df.close > _sma(df.close, 5)


def shock(df, k):
    """One-day fall of k sigma, judged against volatility known the day before."""
    r = np.log(df.close).diff()
    return r < -k * r.rolling(60).std().shift(1), pd.Series(False, df.index)


def month_turn(df, days):
    """Enter so as to hold the last session and the first `days` of the next month (weekday count)."""
    d = df.index.values.astype("datetime64[D]")
    m_end = (d.astype("datetime64[M]") + np.timedelta64(1, "M")).astype("datetime64[D]")
    left = np.busday_count(d + np.timedelta64(1, "D"), m_end)
    done = np.busday_count(d.astype("datetime64[M]").astype("datetime64[D]"), d) + 1
    return pd.Series(left == 1, df.index), pd.Series((done >= days) & (left > 1), df.index)


def crowd_short(df, q):
    """Longs are paying up to stay in: short until funding is back to normal."""
    f = df.funding.rolling(7).mean()
    return (f > f.rolling(365).quantile(q)) & (f > 0.0003), f < f.rolling(365).median()


def crowd_long(df, q):
    f = df.funding.rolling(7).mean()
    return f < f.rolling(365).quantile(1 - q), f > f.rolling(365).median()


FAMILIES = {
    "trend": dict(fn=trend, side=1, hold=None, kinds=("crypto", "etf"), variants=[{"n": 20}, {"n": 50}, {"n": 100}],
        rule="buy when the close is above its {n}-day average, sell when it is below",
        payer="late reader: investors who react slowly to a move and buy after it"),
    "breakout": dict(fn=breakout, side=1, hold=None, kinds=("crypto", "etf"), variants=[{"n": 20}, {"n": 55}],
        rule="buy a close above the prior {n}-day high, sell below the prior half-length low",
        payer="forced seller: shorts stopped out and hedgers who must buy the breakout"),
    "dip": dict(fn=dip, side=1, hold=10, kinds=("crypto", "etf"), variants=[{"n": 3}, {"n": 5}],
        rule="above the 200-day average, buy a 1-sigma {n}-day pullback, sell above the 5-day average or after 10 bars",
        payer="forced seller: holders who need cash now and pay for immediacy"),
    "shock": dict(fn=shock, side=1, hold=5, kinds=("crypto", "etf"), variants=[{"k": 2.0}, {"k": 2.5}],
        rule="buy after a one-day fall of {k} sigma, sell after 5 bars",
        payer="crowded side: leveraged longs liquidated at any price"),
    "month_turn": dict(fn=month_turn, side=1, hold=8, kinds=("etf",), variants=[{"days": 3}],
        rule="hold the last session of the month and the first {days} of the next",
        payer="calendar flow: pensions and funds that must invest on set dates"),
    "crowd_short": dict(fn=crowd_short, side=-1, hold=None, kinds=("crypto",), variants=[{"q": 0.8}, {"q": 0.9}],
        rule="short the perp when 7-day funding is above its 1-year {q} quantile, cover below the median",
        payer="crowded side: leveraged longs paying funding to stay in"),
    "crowd_long": dict(fn=crowd_long, side=1, hold=None, kinds=("crypto",), variants=[{"q": 0.8}, {"q": 0.9}],
        rule="buy spot when 7-day funding is in its lowest 1-year tail ({q}), sell above the median",
        payer="crowded side: shorts paying up to hold their hedge"),
}


def idea_id(market, family, i):
    v = "_".join(f"{k}{x}" for k, x in FAMILIES[family]["variants"][i].items())
    return f"{market}:{family}:{v}"


def parse_id(iid):
    market, family, _ = iid.split(":")
    for i in range(len(FAMILIES[family]["variants"])):
        if idea_id(market, family, i) == iid:
            return market, family, FAMILIES[family]["variants"][i]
    raise KeyError(iid)


def signals(df, family, params):
    en, ex = FAMILIES[family]["fn"](df, **params)
    return en.fillna(False).to_numpy(bool), ex.fillna(False).to_numpy(bool)
