"""Reduce training-only tool events to a chronological, code-free record (WSL)."""
from collections import Counter
import hashlib
import json
from pathlib import Path
import sys
from policy import P, GROUPS

FIELDS = ("status", "guard", "production_diff", "build_test", "duration_seconds",
          "failure", "verify_started", "throttles", "passed")
TOOLS = set("read edit write grep glob bash skill smell_verify todowrite list apply_patch task".split())


def extract(group, arm, folder=P, workspace=Path("/root/rsi-low9-v1")):
    row = GROUPS[group]
    uid = row["id"] + arm
    a = json.loads((folder/"audit"/(uid+".json")).read_text())
    e = json.loads((folder/"evidence"/(uid+".json")).read_text())
    assert row["split"] == a["split"] == "train" and row["id"] == a["id"] == e["id"]
    assert row["language"] == a["language"] and row["smell"] == a["smell"]
    assert a["arm"] == e["arm"] == arm and a["passed"] == e["passed"]
    root = Path(e["raw"]).resolve()
    assert root.is_relative_to(workspace.resolve()/uid)
    (sample,) = (root/uid/"samples").glob("sample-*")
    assert hashlib.sha256((sample/"task.txt").read_bytes()).hexdigest() == a["hashes"]["task.txt"]
    events, counts = [], Counter()
    for log in sorted(sample.glob("run*.events.jsonl")):
        for line in log.open(errors="replace"):
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if obj.get("type") != "tool_use":
                continue
            part = obj["part"]
            tool = part.get("tool", "unknown")
            counts[tool] += 1
            events.append((int(obj["timestamp"]), tool if tool in TOOLS else "other",
                           part.get("state", {}).get("status") == "completed"))
    assert dict(counts) == a["tools"]
    events.sort()
    t0 = events[0][0] if events else 0
    # Times are relative to first tool event, not process start.
    seq = [[round((t-t0)/1000,1), op, "ok" if ok else "error"] for t,op,ok in events]
    record = {k:a[k] for k in FIELDS}
    record.update(tool_events=seq)
    return record


def main():
    folder = Path(sys.argv[1]) if len(sys.argv)>1 else P
    workspace = Path(sys.argv[2]) if len(sys.argv)>2 else Path("/root/rsi-low9-v1")
    out = Path(sys.argv[3]) if len(sys.argv)>3 else P/"v2"/"training.json"
    records = {g:{arm:extract(g, arm, folder, workspace) for arm in "AB"} for g in GROUPS}
    data = json.dumps(records, indent=2, allow_nan=False)
    if out.exists() and out.read_text() != data:
        raise ValueError("Keep previous training data immutable; supply a new output path")
    out.parent.mkdir(exist_ok=True, parents=True)
    out.write_text(data)
    print("training-only event counts", {g:[len(t["tool_events"]) for t in pair.values()] for g,pair in records.items()})


if __name__ == "__main__":
    main()
