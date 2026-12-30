"""Market data. Yahoo daily bars + Binance's official public archive (S3 origin). No keys."""
import csv, io, json, os, time, urllib.error, urllib.parse, urllib.request, zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
import numpy as np
import pandas as pd

CACHE = Path(os.environ.get("DESK_CACHE", Path(__file__).parent / ".cache"))
BINANCE = "https://s3-ap-northeast-1.amazonaws.com/data.binance.vision/data/futures/um"
YAHOO = "https://query1.finance.yahoo.com"


class DataError(Exception):
    pass


def now():
    return datetime.now(timezone.utc)


def http(url, tries=4):
    """GET. Returns None on 404; raises DataError after retries."""
    err = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            err = e
        except Exception as e:
            err = e
        if i < tries - 1:
            time.sleep(2 ** i)
    raise DataError(f"{url}: {err}")


def parse_yahoo(raw, kind, at):
    """-> (bars, quote). bars are split/dividend adjusted; 'complete' marks closed sessions."""
    res = json.loads(raw)["chart"]["result"][0]
    meta, q = res["meta"], res["indicators"]["quote"][0]
    df = pd.DataFrame({k: q[k] for k in ("open", "high", "low", "close", "volume")}, dtype=float)
    adj = np.array(res["indicators"]["adjclose"][0]["adjclose"], dtype=float)
    ratio = adj / df["close"].to_numpy()
    for c in ("open", "high", "low", "close"):
        df[c] *= ratio
    ts = pd.to_datetime(np.array(res["timestamp"]) + meta["gmtoffset"], unit="s")
    df.index = ts.normalize()
    df = df.dropna(subset=["open", "high", "low", "close"])
    df = df[(df[["open", "high", "low", "close"]] > 0).all(axis=1)]
    df = df[~df.index.duplicated(keep="last")].sort_index()
    df["high"] = df[["open", "high", "close"]].max(axis=1)
    df["low"] = df[["open", "low", "close"]].min(axis=1)
    if kind == "crypto":
        df["complete"] = df.index < pd.Timestamp(at.date())
    else:
        end = meta["currentTradingPeriod"]["regular"]["end"]
        session = pd.Timestamp(end + meta["gmtoffset"], unit="s").normalize()
        closed = at.timestamp() > end + 900
        df["complete"] = (df.index < session) | ((df.index == session) & closed)
    quote = {"price": float(meta["regularMarketPrice"]),
             "time": datetime.fromtimestamp(meta["regularMarketTime"], timezone.utc).isoformat()}
    return df, quote


def bars(symbol, kind, start="2005-01-01", max_age=3600, at=None):
    """max_age=0 forces a fresh download (used by SKEPTIC and EXECUTOR)."""
    at = at or now()
    CACHE.mkdir(parents=True, exist_ok=True)
    f = CACHE / f"{symbol}.json"
    if not f.exists() or time.time() - f.stat().st_mtime > max_age:
        p1 = int(datetime.fromisoformat(start).replace(tzinfo=timezone.utc).timestamp())
        raw = http(f"{YAHOO}/v8/finance/chart/{urllib.parse.quote(symbol)}?period1={p1}"
                   f"&period2={int(time.time()) + 86400}&interval=1d")
        if raw is None:
            raise DataError(f"{symbol}: not found")
        parse_yahoo(raw, kind, at)          # validate before caching
        f.write_bytes(raw)
    df, quote = parse_yahoo(f.read_bytes(), kind, at)
    done = df[df["complete"]]
    if len(done) < 300:
        raise DataError(f"{symbol}: only {len(done)} bars")
    age = (pd.Timestamp(at.date()) - done.index[-1]).days
    if age > (2 if kind == "crypto" else 6):
        raise DataError(f"{symbol}: stale, last bar {done.index[-1].date()}")
    return df, quote


def _zip_rows(path):
    f = CACHE / "binance" / path.replace("/", "_")
    if f.exists():
        raw = f.read_bytes()
    else:
        raw = http(f"{BINANCE}/{path}")
        if raw is None:
            return None
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(raw)
    z = zipfile.ZipFile(io.BytesIO(raw))
    return list(csv.reader(io.StringIO(z.read(z.namelist()[0]).decode())))


INTEREST = {"BNBUSDT": 0.0}      # per 8 h; every other perp on the watchlist uses 0.01%


def estimate_funding(perp, days):
    """Daily funding rebuilt from 1-minute premium bars with Binance's published formula: linearly
    time-weighted premium per 8 h window, plus clamp(interest - premium, +/-0.05%)."""
    get = lambda d: _zip_rows(f"daily/premiumIndexKlines/{perp}/1m/{perp}-1m-{d:%Y-%m-%d}.zip")
    with ThreadPoolExecutor(12) as ex:
        parts = list(ex.map(get, days))
    rows = [(int(r[0]), (float(r[1]) + float(r[4])) / 2) for p in parts if p for r in p if r[0].isdigit()]
    if not rows:
        return pd.Series(dtype=float)
    p = pd.Series([r[1] for r in rows], index=pd.to_datetime([r[0] for r in rows], unit="ms")).sort_index()
    g = p.groupby(p.index.floor("8h"))
    avg = g.apply(lambda x: np.average(x, weights=np.arange(1, len(x) + 1)))[g.count() > 450]
    est = avg + np.clip(INTEREST.get(perp, 0.0001) - avg, -0.0005, 0.0005)
    est.index += pd.Timedelta(hours=8)           # it settles at the end of its window
    g = est.groupby(est.index.normalize())
    return g.sum()[g.count() == 3]


def funding(perp, at=None):
    """Daily sum of funding by UTC date it settled. Columns: rate, estimated."""
    at = at or now()
    months = [str(p) for p in pd.period_range("2019-09", at.strftime("%Y-%m"), freq="M")]
    get = lambda m: _zip_rows(f"monthly/fundingRate/{perp}/{perp}-fundingRate-{m}.zip")
    with ThreadPoolExecutor(12) as ex:
        parts = list(ex.map(get, months))
    rows = [(int(r[0]), float(r[2])) for p in parts if p for r in p if r[0].isdigit()]
    if not rows:
        raise DataError(f"{perp}: no funding history")
    s = pd.Series([r[1] for r in rows], index=pd.to_datetime([r[0] for r in rows], unit="ms"))
    out = s.groupby(s.index.normalize()).sum().to_frame("rate")
    out["estimated"] = False
    # The monthly file lags, so fill the gap from daily premium-index files, marked estimated.
    last = out.index[-1]
    today = pd.Timestamp(at.date())
    e = estimate_funding(perp, pd.date_range(last, today - timedelta(days=1)))
    e = e[e.index > last].to_frame("rate")
    if len(e):
        e["estimated"] = True
        out = pd.concat([out, e])
    return out


def open_interest_change(perp, at=None):
    """7-day % change in open interest (coins), from Binance daily metrics files."""
    at = at or now()
    def last(d):
        rows = _zip_rows(f"daily/metrics/{perp}/{perp}-metrics-{d:%Y-%m-%d}.zip")
        return float(sorted(r for r in rows if r[0][0].isdigit())[-1][2]) if rows else None
    a, b = last(at - timedelta(days=1)), last(at - timedelta(days=8))
    return a / b - 1 if a and b else None


def headline(query):
    raw = http(f"{YAHOO}/v1/finance/search?q={urllib.parse.quote(query)}&newsCount=5", tries=2)
    news = json.loads(raw).get("news", []) if raw else []
    if not news:
        return None
    n = max(news, key=lambda x: x.get("providerPublishTime", 0))
    return {"title": n["title"], "source": n["link"], "time": datetime.fromtimestamp(
        n["providerPublishTime"], timezone.utc).isoformat()}
