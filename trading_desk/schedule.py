"""Which routine is due. Each tick runs what was missed, in order, once."""
from datetime import datetime, timedelta
import fcntl, traceback
import bots, dashboard, data
import store as S
from store import CFG

RETRY = timedelta(minutes=15)


def last_due(name, at):
    spec = CFG["routines"][name]
    if spec.startswith("every "):
        h = int(spec[6:-1])
        return at.replace(hour=at.hour - at.hour % h, minute=0, second=0, microsecond=0)
    weekly = spec.startswith("sun ")
    hh, mm = map(int, spec[-5:].split(":"))
    t = at.replace(hour=hh, minute=mm, second=0, microsecond=0)
    while t > at or (weekly and t.weekday() != 6):
        t -= timedelta(days=1)
    return t


def run(name, st):
    """Run one routine and record the outcome. A failure is logged and retried, never hidden."""
    try:
        getattr(bots, name)()
        ok = True
    except Exception as e:
        traceback.print_exc()
        S.journal("ERROR", bot=name, error=f"{type(e).__name__}: {e}")
        ok = False
    st = S.load("state.json", {})            # the auditor writes state too, so re-read
    st.setdefault("last_run", {}), st.setdefault("errors", {})
    if ok:
        st["last_run"][name] = S.stamp()
        st["errors"].pop(name, None)
    else:
        st["errors"][name] = {"time": S.stamp(), "error": S.read_jsonl("journal.jsonl")[-1]["error"]}
    S.save("state.json", st)
    print(f"{S.stamp()} {name}: {'ok' if ok else 'FAILED'}", flush=True)
    return ok


def locked(fn):
    S.DESK.mkdir(parents=True, exist_ok=True)
    with open(S.DESK / ".lock", "w") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        return fn()


def tick():
    def go():
        at, st, ok = data.now(), S.load("state.json", {}), True
        due = []
        for name in CFG["routines"]:
            t = last_due(name, at)
            ran, err = st.get("last_run", {}).get(name), st.get("errors", {}).get(name)
            if ran and datetime.fromisoformat(ran) >= t:
                continue
            if err and at - datetime.fromisoformat(err["time"]) < RETRY:
                continue
            due.append((t, name))
        for _, name in sorted(due, key=lambda x: x[0]):
            ok &= run(name, st)
        try:
            bots.executor()
        except Exception as e:
            S.journal("ERROR", bot="executor", error=f"{type(e).__name__}: {e}")
            traceback.print_exc()
            ok = False
        dashboard.build()
        return ok
    return locked(go)
