"""The /desk folder: every handoff is a file."""
import csv, hashlib, json, os
from pathlib import Path
import yaml
from data import now

HERE = Path(__file__).parent
DESK = Path(os.environ.get("DESK_DIR", HERE / "desk"))
CFG = yaml.safe_load((HERE / "config.yaml").read_text())
TRIALS = ["time", "idea", "stage", "bars", "trades", "sharpe", "total", "gross_per_trade_bps", "round_trip_bps",
          "train_end", "source"]
LEDGER = ["time", "idea", "verdict", "reason", "ideas_tried", "gates"]


def stamp():
    return now().isoformat(timespec="seconds")


def limits():
    return yaml.safe_load((DESK / "risk.yaml").read_text())


def limits_hash():
    return hashlib.sha256((DESK / "risk.yaml").read_bytes()).hexdigest()[:16]


def load(name, default=None):
    f = DESK / name
    return json.loads(f.read_text()) if f.exists() else default


def save(name, obj):
    f = DESK / name
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, indent=1, default=str) + "\n")
    tmp.replace(f)                      # atomic: a crash never leaves half a file


def append_jsonl(name, **row):
    with open(DESK / name, "a") as f:
        f.write(json.dumps({"time": stamp(), **row}, default=str) + "\n")


def read_jsonl(name):
    f = DESK / name
    return [json.loads(x) for x in f.read_text().splitlines() if x] if f.exists() else []


def append_csv(name, fields, row):
    f = DESK / name
    new = not f.exists()
    with open(f, "a", newline="") as fh:
        w = csv.DictWriter(fh, fields)
        if new:
            w.writeheader()
        w.writerow({"time": stamp(), **row})


def read_csv(name):
    f = DESK / name
    if not f.exists():
        return []
    with open(f, newline="") as fh:
        return list(csv.DictReader(fh))


def trials():
    return read_csv("trials.csv")


def ledger():
    return {r["idea"]: r for r in read_csv("ledger.csv")}


def journal(kind, **kw):
    append_jsonl("journal.jsonl", kind=kind, **kw)


def handoff(idea, evidence, owner, nxt):
    """IDEA | EVIDENCE | OWNER | NEXT. No evidence, no sign-off."""
    if not evidence:
        raise ValueError(f"handoff without evidence: {idea}")
    append_jsonl("handoffs.jsonl", idea=idea, evidence=evidence, owner=owner, next=nxt)


def killed():
    return (DESK / "KILL").exists()


def kill(reason):
    if not killed():
        (DESK / "KILL").write_text(f"{stamp()} {reason}\n")
        journal("KILL", reason=reason)
