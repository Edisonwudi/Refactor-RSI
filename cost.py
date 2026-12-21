"""Post-hoc cost check. Count actual rule searches (not model tokens or time)."""
from pathlib import Path
import itertools
import json
import sys
from engine import RULES, discover, options


def probe(task, order):
    for i, r in enumerate(order, 1):
        opt = min(options(task.fn, r), default=None)
        if opt:
            return i, opt[0], opt[-1]
    return len(order), task.before, None


def main():
    src, out = map(Path, sys.argv[1:])
    report = json.loads((out / "report.json").read_text())
    tasks = [t for t in discover(src.resolve()) if t.split == "test"]
    rows = {}
    for tag in ["extract_last", "rsi"]:
        rules = report["policies"][tag]["rules"].split(",")
        assert set(rules) == set(
            RULES
        ), "this cost comparison requires the same operator set"
        rows[tag] = [probe(t, rules) for t in tasks]
    assert [i[1:] for i in rows["rsi"]] == [i[1:] for i in rows["extract_last"]]
    # Enumerate other orders from the cached per-rule results. Never reselect.
    test = [r for r in report["samples"]["rsi"] if r["split"] == "test"]
    orders = []
    for p in itertools.permutations(RULES):
        trials = [
            next(
                (
                    (i, r["alternatives"][op])
                    for i, op in enumerate(p, 1)
                    if r["alternatives"][op]
                ),
                (len(p), r["before"]),
            )
            for r in test
        ]
        orders.append(
            dict(
                rules=list(p),
                calls=sum(i for i, _ in trials),
                cleared=sum(d < 5 for _, d in trials),
            )
        )
    stats = dict(
        functions=[t.fn.name for t in tasks],
        calls={k: [r[0] for r in rs] for k, rs in rows.items()},
        identical_edits=True,
        orders=orders,
    )
    (out / "cost.json").write_text(json.dumps(stats, indent=2))
    print(stats["functions"], stats["calls"])
    print(
        "calls, cleared", sorted(set((row["calls"], row["cleared"]) for row in orders))
    )


if __name__ == "__main__":
    main()
