"""CHIEF, SCOUT, ANALYST, QUANT, SKEPTIC, RISK, EXECUTOR, AUDITOR. Deterministic code, no model calls."""
from datetime import datetime, timedelta
import numpy as np
import pandas as pd
import data, engine, riskwall, rules, stats
import store as S
from store import CFG

MK = CFG["markets"]


def cost_side(market, mult=1):
    m = MK[market]
    return mult * (m["fee"] + m["spread"] + m["slip"]) / 1e4


def ppy(market):
    return 365 if MK[market]["kind"] == "crypto" else 252


def source(market, family=""):
    s = f"Yahoo v8 chart {market}"
    return s + f" + Binance archive {MK[market]['perp']}" if family.startswith("crowd") else s


def history(market, family="", fresh=False):
    """Completed bars only. Funding rules start when Binance funding history starts."""
    df, _ = data.bars(market, MK[market]["kind"], CFG["history_start"], max_age=0 if fresh else 3600)
    df = df[df.complete].drop(columns="complete")
    if family.startswith("crowd"):
        f = data.funding(MK[market]["perp"])
        df = df[df.index >= f.index[0]].copy()
        df["funding"] = f["rate"].reindex(df.index)
        if df["funding"].tail(3).isna().any():
            raise data.DataError(f"{market}: funding is stale")
    return df


def split_date(market, family, df):
    """Fixed the first time a market is tested, so locked data never drifts into QUANT's share."""
    key = market + (":funding" if family.startswith("crowd") else "")
    sp = S.load("splits.json", {})
    if key not in sp:
        sp[key] = str(df.index[int(len(df) * CFG["split"])].date())
        S.save("splits.json", sp)
    return pd.Timestamp(sp[key])


def train(market, family, fresh=False):
    df = history(market, family, fresh)
    return df[df.index < split_date(market, family, df)]


# ---------------------------------------------------------------- research floor
def scout():
    S.handoff("night plan", f"{len(MK)} markets in config.yaml", "SCOUT", "find at most 10 leads")
    tested, snap, cands = {r["idea"] for r in S.trials()}, {}, []
    for m, spec in MK.items():
        try:
            df, q = data.bars(m, spec["kind"], CFG["history_start"], max_age=0)
        except data.DataError as e:
            snap[m] = {"status": "NOT VERIFIED", "error": str(e)}
            continue
        d = df[df.complete]
        r = np.log(d.close).diff()
        sd = r.rolling(60).std().iloc[-1]
        z = lambda n: float(r.tail(n).sum() / (sd * np.sqrt(n)))
        s = dict(price=q["price"], price_time=q["time"], last_bar=str(d.index[-1].date()), source=source(m),
                 ret_1d=float(d.close.pct_change().iloc[-1]), ret_20d=float(d.close.pct_change(20).iloc[-1]),
                 ret_1y=float(d.close.pct_change(ppy(m)).iloc[-1]), vol_ann=float(sd * np.sqrt(ppy(m))),
                 vs_200d=float(d.close.iloc[-1] / d.close.tail(200).mean() - 1),
                 volume_ratio=float(d.volume.tail(5).mean() / d.volume.tail(60).mean()) if d.volume.tail(60).mean() else None)
        heat = {"trend": z(20), "breakout": z(20), "dip": -z(3), "shock": float(-(r / sd).tail(5).min()) / 2,
                "month_turn": 1.0}
        if spec["kind"] == "crypto":
            try:
                f = data.funding(spec["perp"])
                w = f.rate.rolling(7).mean().tail(365)
                pct = float((w < w.iloc[-1]).mean())
                s.update(funding_7d_ann=float(w.iloc[-1] * 365), funding_pctile_1y=pct, funding_date=str(f.index[-1].date()),
                         funding_estimated=bool(f.estimated.iloc[-1]), oi_7d=data.open_interest_change(spec["perp"]))
                heat.update(crowd_short=4 * (pct - .5), crowd_long=4 * (.5 - pct))
            except data.DataError as e:
                s["funding"] = f"NOT VERIFIED: {e}"
        try:
            s["news"] = data.headline(spec["news"]) or "NOT VERIFIED"
        except Exception as e:
            s["news"] = f"NOT VERIFIED: {type(e).__name__}"
        s["x_posts"] = "NOT VERIFIED (no X access)"
        snap[m] = s
        for fam, h in heat.items():
            f = rules.FAMILIES[fam]
            if spec["kind"] not in f["kinds"]:
                continue
            left = [rules.idea_id(m, fam, i) for i in range(len(f["variants"]))]
            left = [i for i in left if i not in tested]
            if left:
                cands.append(dict(idea=left[0], market=m, family=fam, heat=round(h, 3), source=s["source"], time=S.stamp(),
                                  remaining=len(left)))
    cands.sort(key=lambda c: -c["heat"])
    leads, per = [], {}
    for c in cands:                                      # at most two leads a market, so one hot coin can't fill the list
        if per.get(c["market"], 0) < 2 and len(leads) < CFG["max_leads"]:
            leads.append(c)
            per[c["market"]] = per.get(c["market"], 0) + 1
    S.save(f"leads/{data.now():%Y-%m-%d}.json", dict(time=S.stamp(), untested=sum(c["remaining"] for c in cands),
                                                     markets=snap, leads=leads))
    if not any("price" in s for s in snap.values()):
        raise data.DataError("no market could be read")
    S.handoff(f"{len(leads)} leads", f"leads/{data.now():%Y-%m-%d}.json", "ANALYST", "one card per lead")


def latest(folder):
    fs = sorted((S.DESK / folder).glob("*.json"))
    return S.load(f"{folder}/{fs[-1].name}") if fs else None


def _log_trial(iid, stage, df, res, mult):
    m = iid.split(":")[0]
    r = res.ret
    gross = np.mean([t["gross"] + t["funding"] / t["w"] for t in res.trades]) if res.trades else 0
    row = dict(idea=iid, stage=stage, bars=len(r), trades=len(res.trades),
               sharpe=round(stats.sharpe_daily(r) * np.sqrt(ppy(m)), 6), total=round(float(r.sum()), 8),
               gross_per_trade_bps=round(gross * 1e4, 2), round_trip_bps=round(2e4 * cost_side(m, mult), 2),
               train_end=str(df.index[-1].date()), source=source(m, iid.split(":")[1]))
    S.append_csv("trials.csv", S.TRIALS, row)
    return row


def analyst():
    done = {r["idea"] for r in S.trials()}
    for lead in (latest("leads") or {}).get("leads", []):
        iid = lead["idea"]
        if iid in done or (S.DESK / f"ideas/{iid.replace(':', '_')}.json").exists():
            continue
        m, fam, p = rules.parse_id(iid)
        spec = rules.FAMILIES[fam]
        try:
            df = train(m, fam)
        except data.DataError as e:
            S.journal("SKIP", bot="ANALYST", idea=iid, why=str(e))
            continue
        res = engine.run(df, fam, p, cost_side(m))
        gross = np.mean([t["gross"] + t["funding"] / t["w"] for t in res.trades]) if res.trades else 0
        rt = 2 * cost_side(m)
        card = dict(idea=iid, MARKET=f"{m}, daily bars", RULE=spec["rule"].format(**p) + f"; stop {engine.STOP_ATR:g} ATR",
                    WHO_PAYS=spec["payer"], DATA=dict(source=lead["source"], time=lead["time"], known_to=str(df.index[-1].date())),
                    COSTS=dict(round_trip_bps=round(rt * 1e4, 1), gross_edge_bps=round(gross * 1e4, 1)))
        if gross <= rt:                                  # dead ideas still count toward the luck bar
            _log_trial(iid, "ANALYST", df, res, 1)
            S.append_csv("ledger.csv", S.LEDGER, dict(idea=iid, verdict="DROPPED", ideas_tried=len(S.trials()),
                         reason=f"edge {gross*1e4:.0f} bps a trade does not beat {rt*1e4:.0f} bps round-trip cost"))
        else:
            S.save(f"ideas/{iid.replace(':', '_')}.json", card)
            S.handoff(iid, f"gross {gross*1e4:.0f} bps vs cost {rt*1e4:.0f} bps", "QUANT", "backtest at 2x costs")


def quant():
    done = {r["idea"] for r in S.trials()}
    for f in sorted((S.DESK / "ideas").glob("*.json")):
        iid = S.load(f"ideas/{f.name}")["idea"]
        if iid in done:
            continue
        m, fam, p = rules.parse_id(iid)
        try:
            df = train(m, fam)
        except data.DataError as e:
            S.journal("SKIP", bot="QUANT", idea=iid, why=str(e))
            continue
        row = _log_trial(iid, "QUANT", df, engine.run(df, fam, p, cost_side(m, 2)), 2)
        S.handoff(iid, f"trials.csv: train Sharpe {row['sharpe']:.2f}, {row['trades']} trades", "SKEPTIC", "six gates")


def gates(rerun, logged, split, res, market, trial_sharpes, n_trials):
    """All six gates. -> {name: (ok, detail)}"""
    a = np.sqrt(ppy(market))
    r = res.ret
    total = float(r.sum())
    unseen = stats.sharpe_daily(r[r.index >= split]) * a
    t, bar = stats.t_score(r), stats.luck_bar(n_trials)
    dsr = stats.deflated_sharpe(r, trial_sharpes, n_trials)
    mid = len(r) // 2
    h1, h2 = float(r.iloc[:mid].sum()), float(r.iloc[mid:].sum())
    return {
        "RERUN": (abs(rerun - logged) <= max(0.01 * abs(logged), 0.005), f"Sharpe {rerun:.3f} vs logged {logged:.3f}"),
        "UNSEEN": (unseen >= 0.5, f"Sharpe {unseen:.2f} on locked 30% (need 0.5)"),
        "LUCK": (t > bar, f"t {t:.2f} (need {bar:.2f} after {n_trials} ideas)"),
        "DEFLATED": (dsr >= 0.95, f"{dsr:.2f} (need 0.95)"),
        "COSTS": (total > 0, f"{total:+.1%} of capital at 2x costs"),
        "SIZE": (len(res.trades) >= 100 and h1 > 0 and h2 > 0, f"{len(res.trades)} trades, halves {h1:+.1%} / {h2:+.1%}"),
    }


def skeptic():
    led = S.ledger()
    opened = {r["idea"] for r in S.read_csv("exams.csv")}
    todo = [r for r in S.trials() if r["stage"] == "QUANT" and r["idea"] not in led]
    fresh = set()
    for row in todo:
        iid = row["idea"]
        m, fam, p = rules.parse_id(iid)
        tr = S.trials()
        if iid in opened:
            S.append_csv("ledger.csv", S.LEDGER, dict(idea=iid, verdict="KILL", ideas_tried=len(tr),
                         reason="exam was opened but never finished; no second exam"))
            continue
        try:
            df = history(m, fam, fresh=m not in fresh)   # re-download prices: raw data, not QUANT's copy
            fresh.add(m)
            split = split_date(m, fam, df)
        except data.DataError as e:
            S.journal("SKIP", bot="SKEPTIC", idea=iid, why=str(e))
            continue
        S.append_csv("exams.csv", ["time", "idea", "locked_from"], dict(idea=iid, locked_from=split.date()))
        redo = engine.run(df[df.index < split], fam, p, cost_side(m, 2))
        res = engine.run(df, fam, p, cost_side(m, 2))
        g = gates(stats.sharpe_daily(redo.ret) * np.sqrt(ppy(m)), float(row["sharpe"]), split, res, m,
                  [float(x["sharpe"]) / np.sqrt(ppy(x["idea"].split(":")[0])) for x in tr], len(tr))
        fails = [k for k, (ok, _) in g.items() if not ok]
        verdict = "KILL" if fails else "PASS"
        reason = f"{fails[0]}: {g[fails[0]][1]}" if fails else "all six gates passed"
        S.append_csv("ledger.csv", S.LEDGER, dict(idea=iid, verdict=verdict, reason=reason, ideas_tried=len(tr),
                     gates=" | ".join(f"{k} {'ok' if ok else 'FAIL'} {d}" for k, (ok, d) in g.items())))
        S.handoff(iid, reason, "CHIEF", "trading floor" if verdict == "PASS" else "logged forever")


# ---------------------------------------------------------------- trading floor (paper only)
def book():
    return S.load("book.json") or dict(cash=float(CFG["account_size"]), start=float(CFG["account_size"]), positions={},
                                       orders=[], seen=[], peak=float(CFG["account_size"]), day="", day_start=0.0,
                                       equity=float(CFG["account_size"]), gross=0.0)


def mark(b, prices):
    for i, p in b["positions"].items():
        p["mark"] = prices.get(p["market"], p["mark"])
    b["equity"] = b["cash"] + sum(p["side"] * p["qty"] * p["mark"] for p in b["positions"].values())
    b["gross"] = sum(p["qty"] * p["mark"] for p in b["positions"].values())
    today = str(data.now().date())
    if b["day"] != today:
        b["day"], b["day_start"] = today, b["equity"]
    b["peak"] = max(b["peak"], b["equity"])
    if b["equity"] / b["peak"] - 1 <= -S.limits()["max_drawdown"]:
        S.kill(f"drawdown limit: equity {b['equity']:.2f}, peak {b['peak']:.2f}")


def risk():
    b, lim = book(), S.limits()
    mark(b, {})
    for iid, row in S.ledger().items():
        if row["verdict"] != "PASS":
            continue
        m, fam, p = rules.parse_id(iid)
        try:
            df = history(m, fam, fresh=True)
        except data.DataError as e:
            S.journal("SKIP", bot="RISK", idea=iid, why=str(e))
            continue
        last, px = str(df.index[-1].date()), float(df.close.iloc[-1])
        key = f"{iid}@{last}"
        if key in b["seen"] or any(o["idea"] == iid for o in b["orders"]):
            continue
        base = dict(idea=iid, market=m, signal_date=last, price=px, created=S.stamp())
        if iid in b["positions"]:
            pos = b["positions"][iid]
            _, ex = rules.signals(df, fam, p)
            held, hold = int((df.index >= pos["entry_date"]).sum()), rules.FAMILIES[fam]["hold"]
            if ex[-1] or (hold and held >= hold):
                b["orders"].append(dict(base, action="EXIT", side=-pos["side"], qty=pos["qty"]))
        else:
            res = engine.run(df, fam, p, cost_side(m, 2))
            if res.pending == "ENTER":
                side = rules.FAMILIES[fam]["side"]
                o = dict(base, action="ENTER", side=side, stop_dist=res.stop_dist, stop=px - side * res.stop_dist,
                         qty=riskwall.size(px, res.stop_dist, b["equity"], lim))
                bad = riskwall.check(o, b, lim, kind=MK[m]["kind"], passed=True, kill=S.killed())
                if bad:
                    S.journal("BLOCKED", bot="RISK", order=o, why=bad)
                else:
                    b["orders"].append(o)
                    S.handoff(iid, f"sized {o['qty']:.6g} at {px:.6g}, stop {o['stop']:.6g}", "EXECUTOR", "paper order")
        b["seen"] = (b["seen"] + [key])[-500:]
    S.save("book.json", b)


def _fill(b, iid, market, side, qty, planned, raw_px, why):
    """Paper fill: spread and slippage move the price against us, the fee is taken in cash."""
    m = MK[market]
    px = raw_px * (1 + side * (m["spread"] + m["slip"]) / 1e4)
    fee = qty * px * m["fee"] / 1e4
    b["cash"] -= side * qty * px + fee
    S.journal("FILL", bot="EXECUTOR", idea=iid, market=market, side=side, qty=qty, planned=planned, filled=px, fee=fee,
              slippage_bps=round(side * (px / planned - 1) * 1e4, 2), why=why)
    return px


def executor():
    """Runs on every tick. No live broker code exists here."""
    b = book()
    need = {o["market"] for o in b["orders"]} | {p["market"] for p in b["positions"].values()}
    if not need:
        return
    at, feed = data.now(), {}
    for m in need:
        try:
            feed[m] = data.bars(m, MK[m]["kind"], CFG["history_start"], max_age=0)
        except data.DataError as e:
            S.journal("SKIP", bot="EXECUTOR", market=m, why=str(e))
    # Stops first: protective exits run even when KILL exists.
    for iid, p in list(b["positions"].items()):
        if p["market"] not in feed:
            continue
        df, q = feed[p["market"]]
        crypto = MK[p["market"]]["kind"] == "crypto"
        since = df[df.index > p["checked"]] if crypto else df[df.index >= p["checked"]]
        px = None
        for _, r in since.iterrows():
            if (r.low <= p["stop"]) if p["side"] > 0 else (r.high >= p["stop"]):
                px = min(r.open, p["stop"]) if p["side"] > 0 else max(r.open, p["stop"])
                break
        if px is None and (q["price"] - p["stop"]) * p["side"] <= 0:
            px = q["price"]
        if px is not None:
            _fill(b, iid, p["market"], -p["side"], p["qty"], p["stop"], px, "stop")
            del b["positions"][iid]
            b["orders"] = [o for o in b["orders"] if o["idea"] != iid]
            continue
        if p["side"] < 0:                                # perp shorts receive (or pay) funding
            f = data.funding(MK[p["market"]]["perp"])
            f = f[(f.index > p["funded"]) & (f.index < pd.Timestamp(at.date()))]
            if len(f):
                amt = float(f.rate.sum()) * p["qty"] * p["mark"]
                b["cash"] += amt
                p["funded"] = str(f.index[-1].date())
                S.journal("FUNDING", bot="EXECUTOR", idea=iid, amount=amt, estimated=bool(f.estimated.any()))
        # Re-read the current bar next time; its low can still change. Skip only finished bars.
        fin = df[df.complete]
        p["checked"] = max(p["checked"], str(fin.index[-1].date()))
    mark(b, {m: q["price"] for m, (_, q) in feed.items()})
    passed = {i for i, r in S.ledger().items() if r["verdict"] == "PASS"}
    keep = []
    for o in b["orders"]:
        iid, m = o["idea"], o["market"]
        if m not in feed:
            keep.append(o)
            continue
        df, q = feed[m]
        sig = pd.Timestamp(o["signal_date"])
        age = (pd.Timestamp(at.date()) - sig).days
        if MK[m]["kind"] == "crypto":
            quote_age = at - datetime.fromisoformat(q["time"])
            raw, date, dead = (q["price"] if quote_age < timedelta(minutes=30) else None), str(at.date()), age > 1
        else:
            nxt = df[df.index > sig]
            raw, date = (float(nxt.open.iloc[0]), str(nxt.index[0].date())) if len(nxt) else (None, None)
            dead = age > 6
        if o["action"] == "ENTER" and dead:
            S.journal("EXPIRED", bot="EXECUTOR", order=o)
            continue
        if raw is None:
            keep.append(o)
            continue
        if o["action"] == "EXIT":
            _fill(b, iid, m, o["side"], o["qty"], o["price"], raw, "signal")
            del b["positions"][iid]
        else:
            stop = raw - o["side"] * o["stop_dist"]
            bad = riskwall.check(dict(o, price=raw, stop=stop), b, S.limits(), kind=MK[m]["kind"],
                                 passed=iid in passed, kill=S.killed())
            if bad:
                S.journal("BLOCKED", bot="EXECUTOR", order=o, why=bad)
                continue
            px = _fill(b, iid, m, o["side"], o["qty"], o["price"], raw, "signal")
            b["positions"][iid] = dict(market=m, side=o["side"], qty=o["qty"], entry=px, entry_date=date, stop=stop,
                                       checked=date, funded=date, mark=q["price"])
        mark(b, {})
    b["orders"] = keep
    mark(b, {})
    S.save("book.json", b)


# ---------------------------------------------------------------- audit and brief
def auditor():
    import schedule
    st, issues = S.load("state.json", {}), []
    for name in CFG["routines"]:
        due = schedule.last_due(name, data.now() - timedelta(hours=2))
        ran = st.get("last_run", {}).get(name)
        if name != "auditor" and ran and datetime.fromisoformat(ran) < due:
            issues.append(f"{name} missed its {due:%a %H:%M} UTC run")
    issues += [f"{k} failed: {v['error']}" for k, v in st.get("errors", {}).items()]
    b = book()
    cash = b["start"]
    for r in S.read_jsonl("journal.jsonl"):
        if r["kind"] == "FILL":
            cash -= r["side"] * r["qty"] * r["filled"] + r["fee"]
        elif r["kind"] == "FUNDING":
            cash += r["amount"]
    if abs(cash - b["cash"]) > 0.01:
        issues.append(f"book cash {b['cash']:.2f} does not match journal {cash:.2f}")
        S.kill(issues[-1])
    h = S.limits_hash()
    if st.get("risk_hash") and st["risk_hash"] != h:
        S.journal("RISK_YAML_CHANGED", old=st["risk_hash"], new=h)
        issues.append("risk.yaml changed since the last check; confirm that was you")
    st["risk_hash"] = h
    S.save("state.json", st)
    S.append_csv("equity.csv", ["time", "equity"], dict(equity=round(b["equity"], 2)))
    S.save("health.json", dict(time=S.stamp(), issues=issues, kill=S.killed(), equity=b["equity"]))


def lesson():
    """One proposal from the week's fills. It changes nothing by itself."""
    cut = (data.now() - timedelta(days=7)).isoformat()
    fills = [r for r in S.read_jsonl("journal.jsonl") if r["kind"] == "FILL" and r["time"] >= cut]
    if not fills:
        text = "No fills this week, so there is nothing to learn from execution yet."
    else:
        got = np.mean([r["slippage_bps"] for r in fills])
        want = np.mean([MK[r["market"]]["spread"] + MK[r["market"]]["slip"] for r in fills])
        text = f"{len(fills)} fills slipped {got:.1f} bps on average against {want:.1f} assumed. " + (
            "PROPOSAL: raise the cost assumption in config.yaml and retest." if got > 2 * want else "Cost assumptions hold.")
    S.append_jsonl("lessons.jsonl", text=text, fills=len(fills), status="PROPOSED" if "PROPOSAL" in text else "NOTED")
    S.handoff("weekly lesson", text, "CHIEF", "owner decides")


def chief():
    lead, b, led = latest("leads") or {}, book(), S.ledger()
    cut = (data.now() - timedelta(hours=24)).isoformat()
    new = [r for r in led.values() if r["time"] >= cut]
    count = lambda v, rows: sum(r["verdict"] == v for r in rows)
    pct = lambda x: "n/a" if x is None else f"{x:+.1%}"
    out = [f"# Morning brief, {data.now():%Y-%m-%d %H:%M} UTC", "", "PAPER ONLY. Not financial advice.", "", "## Decisions for you", ""]
    dec = []
    if S.killed():
        dec.append(f"KILL is on: {(S.DESK / 'KILL').read_text().strip()}. Delete desk/KILL to resume.")
    dec += [f"Lesson: {x['text']}" for x in S.read_jsonl("lessons.jsonl")[-1:] if x["status"] == "PROPOSED"]
    dec += [f"Health: {i}" for i in S.load("health.json", {}).get("issues", [])]
    if lead and not lead["untested"]:
        dec.append("Every idea on the menu has been tested. Add markets or rule families, not looser gates.")
    out += [f"- {d}" for d in dec] or ["- None."]
    out += ["", "## Research", "", f"Last 24 h: {len(new)} ideas judged: {count('PASS', new)} PASS, {count('KILL', new)} KILL, "
            f"{count('DROPPED', new)} dropped on costs. All time: {len(led)} judged, {count('PASS', led.values())} PASS. "
            f"Luck bar now t > {stats.luck_bar(len(S.trials())):.2f}.", ""]
    if new:
        out += ["| Idea | Verdict | First reason |", "|---|---|---|"] + [f"| {r['idea']} | {r['verdict']} | {r['reason']} |" for r in new]
    out += ["", "## Paper book", "", f"Equity ${b['equity']:,.2f} ({pct(b['equity'] / b['start'] - 1)} since start), "
            f"{len(b['positions'])} positions, {len(b['orders'])} orders waiting."]
    out += [f"- {i}: {'long' if p['side'] > 0 else 'short'} {p['qty']:.6g} from {p['entry']:.6g}, stop {p['stop']:.6g}, mark {p['mark']:.6g}"
            for i, p in b["positions"].items()]
    out += ["", "## Markets", "", f"Read {lead.get('time', 'never')}. Price from Yahoo; funding and open interest from Binance's archive.", "",
            "| Market | Price | Last bar | 1 day | 20 bars | 1 year | vs 200d avg | Funding, ann. | OI 7d |", "|---|---|---|---|---|---|---|---|---|"]
    for m, s in lead.get("markets", {}).items():
        out.append(f"| {m} | NOT VERIFIED: {s['error']} |" + " |" * 7 if "error" in s else
                   f"| {m} | {s['price']:,.6g} | {s['last_bar']} | {pct(s['ret_1d'])} | {pct(s['ret_20d'])} | {pct(s['ret_1y'])} | {pct(s['vs_200d'])} | "
                   f"{pct(s.get('funding_7d_ann'))}{' est.' if s.get('funding_estimated') else ''} | {pct(s.get('oi_7d'))} |")
    out += ["", "## Headlines (context only, never traded)", ""]
    seen = set()
    for m, s in lead.get("markets", {}).items():
        n = s.get("news")
        if isinstance(n, dict) and n["source"] not in seen:
            seen.add(n["source"])
            title = n["title"].replace("[", "(").replace("]", ")")
            out.append(f"- {m}: [{title}]({n['source']}), {n['time'][:16]}")
    out += ["- X posts: NOT VERIFIED, this desk has no X access.", "", "## Next events", ""]
    today = str(data.now().date())
    out += [f"- {e['date']}: {e['what']} ([source]({e['source']}))" for e in CFG["events"] if e["date"] >= today][:5] or ["- None listed; update config.yaml."]
    f = S.DESK / f"briefs/{today}.md"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("\n".join(out) + "\n")
