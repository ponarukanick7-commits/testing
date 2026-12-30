import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
import numpy as np
import pandas as pd
import pytest
sys.path.insert(0, str(Path(__file__).parent.parent))
import bots, data, engine, riskwall, rules, schedule, stats
import store as S

LIM = dict(mode="paper", risk_per_trade=.005, daily_loss_halt=.02, max_drawdown=.15, max_position=.25, max_gross=1.0,
           short_allowed=["crypto"])


def fake(n=1500, seed=0, drift=0.0, end="2026-12-29"):
    g = np.random.default_rng(seed)
    r = g.normal(drift, .02, n)
    c = 100 * np.exp(np.cumsum(r))
    o = np.r_[100, c[:-1]] * np.exp(g.normal(0, .003, n))
    h, l = np.maximum(o, c) * (1 + abs(g.normal(0, .005, n))), np.minimum(o, c) * (1 - abs(g.normal(0, .005, n)))
    df = pd.DataFrame(dict(open=o, high=h, low=l, close=c, volume=1e6), index=pd.date_range(end=end, periods=n))
    df["funding"] = g.normal(.0003, .0006, n)
    return df


ALL = [(f, p) for f, s in rules.FAMILIES.items() for p in s["variants"]]


@pytest.mark.parametrize("fam,p", ALL)
def test_no_lookahead(fam, p):
    df = fake()
    en, ex = rules.signals(df, fam, p)
    assert en.any()
    for cut in (700, 1001, 1333):
        e2, x2 = rules.signals(df.iloc[:cut], fam, p)
        assert (e2 == en[:cut]).all() and (x2 == ex[:cut]).all()


@pytest.mark.parametrize("fam,p", ALL)
def test_daily_pnl_equals_trade_ledger(fam, p):
    df = fake(seed=3)
    r = engine.run(df, fam, p, .003)
    assert r.trades
    end = r.trades[-1]["exit"]
    # drop any trade still open at the end
    assert abs(r.ret[:end].sum() - sum(t["net"] for t in r.trades)) < 1e-9 + (0.003 * .25 if r.ret[end:].iloc[1:].any() else 0)
    assert min(t["net"] for t in r.trades) > -.02
    assert r.ret.sum() < engine.run(df, fam, p, 0).ret.sum()


def test_entry_is_next_open_and_gap_stop_fills_at_open(monkeypatch):
    df = fake(60)
    df[["open", "high", "low", "close"]] = [100., 101., 99., 100.]
    df.iloc[41, :4] = [80., 81., 79., 80.]
    en, ex = np.zeros(60, bool), np.zeros(60, bool)
    en[30:] = True
    monkeypatch.setattr(rules, "signals", lambda *a: (en, ex))
    r = engine.run(df, "trend", {}, 0)
    assert len(r.trades) == 1                              # stopped out, and not re-entered on the same signal
    t = r.trades[0]
    assert t["entry"] == df.index[31] and t["entry_px"] == 100 and t["exit_px"] == 80 and t["why"] == "stop"


def test_stats():
    assert stats.luck_bar(1) == 3.0 and stats.luck_bar(1000) > 4
    r = np.random.default_rng(1).normal(.0005, .01, 3000)
    assert stats.deflated_sharpe(r, [.01, .02], 2) > stats.deflated_sharpe(r, [.01, .02], 500)


def verdict(ret, trades=150, n=20):
    idx = pd.date_range("2016-01-01", periods=len(ret))
    s = pd.Series(ret, idx)
    res = engine.Result(s, [None] * trades)
    g = bots.gates(1.0, 1.0, idx[int(len(ret) * .7)], res, "SPY", [0.0, .01], n)
    return all(ok for ok, _ in g.values())


def test_gates_kill_noise_and_pass_a_real_edge():
    g = np.random.default_rng(7)
    assert sum(verdict(g.normal(0, .01, 2500)) for _ in range(400)) <= 1
    assert sum(verdict(g.normal(.0013, .01, 2500)) for _ in range(50)) >= 40      # a true Sharpe of about 2
    assert not verdict(g.normal(.0013, .01, 2500), trades=99)


ORDER = dict(side=1, qty=5., price=100., stop=95.)
BOOK = dict(equity=10000., gross=0., day_start=10000., peak=10000.)


def wall(o={}, b={}, l={}, **k):
    a = dict(kind="etf", passed=True, kill=False) | k
    return riskwall.check(ORDER | o, BOOK | b, LIM | l, **a)


def test_wall():
    assert wall() == []
    for bad in (dict(o=dict(qty=11.)), dict(o=dict(qty=30., stop=99.)), dict(o=dict(stop=None)), dict(o=dict(stop=101.)),
                dict(o=dict(side=-1, stop=105.)), dict(o=dict(qty=float("nan"))), dict(b=dict(gross=9900.)),
                dict(b=dict(equity=9799.)), dict(b=dict(peak=12000.)), dict(l=dict(mode="live")), dict(kill=True), dict(passed=False)):
        assert wall(**bad), bad
    assert wall(o=dict(side=-1, stop=105.), kind="crypto") == []


@pytest.fixture
def desk(tmp_path, monkeypatch):
    import yaml
    monkeypatch.setattr(S, "DESK", tmp_path)
    (tmp_path / "risk.yaml").write_text(yaml.safe_dump(LIM))
    return tmp_path


def test_paper_trade_round_trip(desk, monkeypatch):
    """PASS -> sized -> filled -> stopped -> cash reconciles; an idea without a PASS never trades."""
    clock = [datetime(2026, 12, 30, 5, 30, tzinfo=timezone.utc)]
    monkeypatch.setattr(data, "now", lambda: clock[0])
    monkeypatch.setattr(S, "now", lambda: clock[0])
    df = fake()
    df["complete"] = True
    price = [float(df.close.iloc[-1])]
    monkeypatch.setattr(data, "bars", lambda *a, **k: (df, dict(price=price[0], time=clock[0].isoformat())))
    real = engine.run
    def pending(*a, **k):
        r = real(*a, **k)
        r.pending = "ENTER"
        return r
    monkeypatch.setattr(engine, "run", pending)
    for iid, v in (("BTC-USD:trend:n20", "PASS"), ("ETH-USD:trend:n20", "KILL")):
        S.append_csv("ledger.csv", S.LEDGER, dict(idea=iid, verdict=v, reason="t"))
    bots.risk(); bots.risk()
    b = S.load("book.json")
    assert [o["idea"] for o in b["orders"]] == ["BTC-USD:trend:n20"]
    (desk / "KILL").write_text("x")                         # KILL blocks the entry at fill time too
    bots.executor()
    assert not S.load("book.json")["positions"]
    (desk / "KILL").unlink()
    S.save("book.json", b)
    bots.executor()
    b = S.load("book.json")
    pos = b["positions"]["BTC-USD:trend:n20"]
    assert pos["entry"] > price[0] and not b["orders"]
    assert pos["qty"] * abs(price[0] - pos["stop"]) <= 50.01
    price[0] = pos["stop"] * .99
    (desk / "KILL").write_text("x")                         # a protective stop still runs under KILL
    bots.executor()
    (desk / "KILL").unlink()
    b = S.load("book.json")
    assert not b["positions"] and 9930 < b["equity"] < 9960 and b["equity"] == b["cash"]
    bots.auditor()
    assert not S.killed()
    b["cash"] += 5
    S.save("book.json", b)
    bots.auditor()
    assert S.killed()


def test_drawdown_writes_kill(desk):
    b = bots.book()
    b["cash"] = 8400.
    bots.mark(b, {})
    assert S.killed()


def test_no_second_exam(desk):
    iid = "SPY:trend:n20"
    S.append_csv("trials.csv", S.TRIALS, dict(idea=iid, stage="QUANT", sharpe=1))
    S.append_csv("exams.csv", ["time", "idea", "locked_from"], dict(idea=iid, locked_from="2020-01-01"))
    bots.skeptic()
    assert S.ledger()[iid]["verdict"] == "KILL"


def test_schedule_runs_each_due_routine_once_and_survives_a_crash(desk, monkeypatch):
    calls = []
    for n in S.CFG["routines"]:
        monkeypatch.setattr(bots, n, lambda n=n: calls.append(n))
    def boom():
        raise RuntimeError("x")
    monkeypatch.setattr(bots, "quant", boom)
    assert schedule.tick() is False
    assert "quant" in S.load("state.json")["errors"] and len(calls) == 7
    schedule.tick()
    assert len(calls) == 7
    at = datetime(2026, 12, 30, 12, 45, tzinfo=timezone.utc)
    assert schedule.last_due("scout", at) == at.replace(day=29, hour=22, minute=0)
    assert schedule.last_due("lesson", at) == at.replace(day=27, hour=12, minute=0)
    assert schedule.last_due("auditor", at) == at.replace(hour=12, minute=0)


def test_incomplete_bar_is_flagged():
    import json
    day = int(datetime(2026, 12, 29, tzinfo=timezone.utc).timestamp())
    q = {k: [1., 1.] for k in ("open", "high", "low", "close", "volume")}
    raw = json.dumps(dict(chart=dict(result=[dict(meta=dict(gmtoffset=0, regularMarketPrice=1, regularMarketTime=day),
        timestamp=[day, day + 86400], indicators=dict(quote=[q], adjclose=[dict(adjclose=[1., 1.])]))])))
    df, _ = data.parse_yahoo(raw, "crypto", datetime(2026, 12, 30, 9, tzinfo=timezone.utc))
    assert list(df.complete) == [True, False]


def test_dashboard_embeds_data_safely(desk):
    import dashboard, json
    S.append_csv("ledger.csv", S.LEDGER, dict(idea="SPY:trend:n20", verdict="KILL", reason="x",
                 gates="RERUN ok Sharpe 1.0 vs logged 1.0 | LUCK FAIL t 1.19 (need 3.00 after 10 ideas)"))
    S.save("leads/2026-12-30.json", dict(time="t", markets=dict(SPY=dict(news=dict(title="</script><b>", source="https://x")))))
    dashboard.build()
    html = (desk / "dashboard.html").read_text()
    assert html.count("</script>") == (Path(__file__).parent.parent / "dashboard.html").read_text().count("</script>")
    d = json.loads(html.split('id="data">')[1].split("</script>")[0])
    row = next(i for i in d["ideas"] if i["verdict"])
    assert [g["ok"] for g in row["gates"]] == [True, False] and len(d["ideas"]) == 158
