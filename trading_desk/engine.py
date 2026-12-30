"""One bar-by-bar simulator. Signal at close t, trade at open t+1, stop on every trade."""
from dataclasses import dataclass, field
import numpy as np
import pandas as pd
import rules

STOP_ATR = 3.0


def atr(df, n=20):
    pc = df.close.shift(1)
    tr = pd.concat([df.high - df.low, (df.high - pc).abs(), (df.low - pc).abs()], axis=1).max(axis=1)
    return tr.rolling(n).mean()


@dataclass
class Result:
    ret: pd.Series                    # daily P&L as a share of fixed capital, net
    trades: list = field(default_factory=list)
    pending: str | None = None        # ENTER / EXIT for the bar after the last one
    stop_dist: float = 0.0


def run(df, family, params, cost_side, risk=0.005, cap=0.25):
    """cost_side: fraction of notional paid per side."""
    spec = rules.FAMILIES[family]
    side, hold = spec["side"], spec["hold"]
    en, ex = rules.signals(df, family, params)
    o, h, l, c = (df[k].to_numpy(float) for k in ("open", "high", "low", "close"))
    a = atr(df).to_numpy(float)
    f = df["funding"].fillna(0).to_numpy(float) if "funding" in df else np.zeros(len(df))
    n = len(df)
    pnl = np.zeros(n)
    trades, pos, pending, armed = [], None, None, True

    def close(t, px, why):
        nonlocal pos
        cost = pos["w"] * cost_side * (px / pos["px"])
        pnl[t] += side * pos["w"] * (px - pos["mark"]) / pos["px"] - cost
        gross = side * (px / pos["px"] - 1)
        trades.append(dict(entry=df.index[pos["t"]], exit=df.index[t], entry_px=pos["px"], exit_px=px, w=pos["w"],
                           gross=gross, funding=pos["fund"], net=pos["w"] * gross - pos["cost"] - cost + pos["fund"],
                           why=why))
        pos = None

    for t in range(n):
        if pending == "EXIT" and pos:
            close(t, o[t], "signal")
        elif pending == "ENTER" and not pos:
            dist = STOP_ATR * a[t - 1]
            w = min(cap, risk * o[t] / dist)
            pos = dict(t=t, px=o[t], mark=o[t], stop=o[t] - side * dist, w=w, cost=w * cost_side, fund=0.0)
            pnl[t] -= w * cost_side
        pending = None
        if pos:
            hit = l[t] <= pos["stop"] if side > 0 else h[t] >= pos["stop"]
            if hit:                                     # a gap through the stop fills at the open
                px = min(o[t], pos["stop"]) if side > 0 else max(o[t], pos["stop"])
                close(t, px, "stop")
                armed = False
            else:
                pnl[t] += side * pos["w"] * (c[t] - pos["mark"]) / pos["px"]
                pos["mark"] = c[t]
                if side < 0:                            # shorts are perps: they receive funding
                    fr = pos["w"] * f[t] * c[t] / pos["px"]
                    pnl[t] += fr
                    pos["fund"] += fr
        if not en[t]:
            armed = True                                # after a stop, wait for a fresh signal
        if pos:
            if ex[t] or (hold and t - pos["t"] + 1 >= hold):
                pending = "EXIT"
        elif en[t] and not ex[t] and armed and a[t] > 0:
            pending = "ENTER"
    return Result(pd.Series(pnl, df.index), trades, pending, STOP_ATR * a[-1] if n else 0.0)
