import unittest
from experiment import parse, Proposer
from engine import RULES
import json
from pathlib import Path


class PolicyTest(unittest.TestCase):
    def test_closed_rules(self):
        for name in [
            "",
            "eval",
            "guard,guard",
            "extract,delete",
            "guard,",
            "threshold=6",
        ]:
            with self.assertRaises(ValueError):
                parse({"rules": name})

    def test_ordering(self):
        records = json.loads(Path("offline/proposals.json").read_text())
        for r in records:
            inp = r["input"]
            self.assertEqual(
                r["proposal"],
                Proposer.greedy(inp["current"], inp["traces"], inp["trials"]),
            )
            self.assertTrue(
                all(
                    set(x) == {"before", "after", "alternatives", "operation"}
                    for x in inp["traces"]
                )
            )

    def test_coding_plan(self):
        proposals = json.loads(Path("coding/proposals.json").read_text())
        self.assertEqual(len(proposals), 2)
        for r in proposals:
            self.assertEqual(r["model"], "glm-5.3-flash")
            self.assertTrue(r["tokens"] > 0)
            self.assertEqual(set(parse(r["proposal"])), set(RULES))
            self.assertEqual(len(r["input"]["traces"]), 4)
        costs = json.loads(Path("coding/cost.json").read_text())
        self.assertTrue(costs["identical_edits"])
        self.assertEqual(
            costs["calls"], {"extract_last": [4, 4, 4, 4], "rsi": [1, 4, 4, 1]}
        )
        report = json.loads(Path("coding/report.json").read_text())
        self.assertEqual(report["policies"]["rsi"], proposals[0]["proposal"])
        self.assertEqual(report["counts"]["rsi"]["test"], 2)

    def test_cost_claim(self):
        report = json.loads(Path("offline/cost.json").read_text())
        self.assertEqual(len(report["orders"]), 24)
        self.assertEqual({x["cleared"] for x in report["orders"]}, {2})
        self.assertEqual(sum(report["calls"]["rsi"]), 10)
        self.assertEqual(sum(report["calls"]["extract_last"]), 16)
        self.assertTrue(report["identical_edits"])

    def test_split(self):
        rows = json.loads(Path("offline/report.json").read_text())["samples"]["rsi"]
        self.assertEqual(
            [sum(x["split"] == s for x in rows) for s in ["train", "dev", "test"]],
            [4, 2, 4],
        )
        for a in rows:
            self.assertEqual(a["cleared"], max(a["helper"], a["target"]) < 5)
            self.assertFalse(
                any(a["path"] == b["path"] and a["split"] != b["split"] for b in rows)
            )


if __name__ == "__main__":
    unittest.main()
