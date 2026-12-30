"""Collects /desk into one JSON object and writes desk/dashboard.{json,html}. Reads only; decides nothing."""
import json, os, re
from pathlib import Path
import bots, data, rules
import store as S
from store import CFG

GATE = re.compile(r"^(\w+) (ok|FAIL) (.*)$")


def collect():
    led, lead, st, b = S.ledger(), bots.latest("leads") or {}, S.load("state.json", {}), bots.book()
    ideas = []
    for m, spec in CFG["markets"].items():
        for fam, f in rules.FAMILIES.items():
            if spec["kind"] in f["kinds"]:
                for i, p in enumerate(f["variants"]):
                    iid = rules.idea_id(m, fam, i)
                    r = led.get(iid)
                    row = dict(market=m, family=fam, variant=next(iter(p.values())), verdict=r["verdict"] if r else None)
                    if r:
                        row.update(time=r["time"], reason=r["reason"], gates=[
                            dict(name=g[1], ok=g[2] == "ok", detail=g[3])
                            for g in map(GATE.match, (r["gates"] or "").split(" | ")) if g])
                    ideas.append(row)
    keep = ("price", "price_time", "last_bar", "ret_1d", "ret_20d", "ret_1y", "vs_200d", "funding_7d_ann", "news", "error")
    now = data.now()
    return dict(
        updated=S.stamp(), read=lead.get("time"),
        runner="github" if os.environ.get("GITHUB_ACTIONS") else os.environ.get("DESK_RUNNER", "manual"),
        kill=(S.DESK / "KILL").read_text().strip() if S.killed() else None,
        issues=S.load("health.json", {}).get("issues", []), limits=S.limits(),
        book={k: b[k] for k in ("equity", "start", "peak", "positions", "orders")},
        equity=S.read_csv("equity.csv"), ideas=ideas,
        markets={m: {k: v for k, v in s.items() if k in keep} for m, s in lead.get("markets", {}).items()},
        routines=[dict(name=n, spec=s, last=st.get("last_run", {}).get(n), failed=n in st.get("errors", {}))
                  for n, s in CFG["routines"].items()],
        events=[e for e in CFG["events"] if e["date"] >= str(now.date())])


def build():
    d = collect()
    S.save("dashboard.json", d)
    text = json.dumps(d, ensure_ascii=False, default=str).replace("<", "\\u003c")
    page = (Path(__file__).parent / "dashboard.html").read_text()
    (S.DESK / "dashboard.html").write_text(page.replace('id="data">null<', f'id="data">{text}<'))
