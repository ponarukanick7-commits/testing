"""python trading_desk night|tick|daemon|brief|dashboard|kill|status"""
import os, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import bots, dashboard, schedule
import store as S

NIGHT = ["scout", "analyst", "quant", "skeptic", "risk", "executor", "auditor", "chief"]


def main():
    cmd = sys.argv[1] if len(sys.argv) == 2 else ""
    if cmd == "night":                       # the whole pipeline now, in order
        ok = schedule.locked(lambda: all([schedule.run(n, {}) for n in NIGHT]))
        dashboard.build()
        return 0 if ok else 1
    if cmd == "dashboard":
        dashboard.build()
        print(S.DESK / "dashboard.html")
        return 0
    if cmd == "tick":
        return 0 if schedule.tick() else 1
    if cmd == "daemon":
        os.environ["DESK_RUNNER"] = "daemon"
        while True:
            schedule.tick()
            time.sleep(60)
    if cmd == "kill":
        S.kill("owner")
        return 0
    if cmd == "brief":
        f = sorted((S.DESK / "briefs").glob("*.md"))
        print(f[-1].read_text() if f else "no brief yet")
        return 0
    if cmd == "status":
        b = bots.book()
        print(f"equity {b['equity']:.2f}  positions {len(b['positions'])}  orders {len(b['orders'])}  kill {S.killed()}")
        return 0
    print(__doc__)
    return 2


sys.exit(main())
