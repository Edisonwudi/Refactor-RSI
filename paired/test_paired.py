import json
import unittest
from report import paired, summary
from policy import PLAN, P, validate, GROUPS


class TrialTests(unittest.TestCase):
    def test_holdout(self):
        rows = paired()
        for g in GROUPS:
            subset = [r for r, a, b in rows if r["id"].startswith(g)]
            self.assertEqual(len({r["project"] for r in subset}), 3)
            self.assertEqual(
                sorted(r["first"] for r in subset if r["split"] == "test"), ["A", "B"]
            )
        proposal = json.loads((P / "proposal.json").read_text())
        self.assertEqual(
            {r["id"] for r in proposal["input"]}, {r["id"] for r in GROUPS.values()}
        )
        self.assertEqual(
            (P / "train-policy.json").read_bytes(),
            (P / "test-policy.json").read_bytes(),
        )
        self.assertEqual(validate(proposal["candidate"]["rules"]), "GFBFFFBBF")
        with self.assertRaises(ValueError):
            validate("invalid")

    def test_evidence(self):
        for row, a, b in paired():
            for d in [a, b]:
                self.assertEqual(d["receipt_status"], d["status"])
                self.assertEqual(
                    d["passed"], d["status"] == "PASS" and d["accepted"] == "True"
                )
                self.assertTrue(d["task_injected"] == (d["arm"] == "B"))
                if d["passed"]:
                    self.assertTrue(
                        d["production_diff"]
                        and d["build_test"]
                        and d["guard"] == "passed"
                    )
        test = [r for r in paired() if r[0]["split"] == "test"]
        self.assertEqual(
            summary(test),
            json.loads((P / "results" / "paired-results.json").read_text())["test"],
        )
        self.assertEqual(
            [r["id"] for r, a, b in test if a["passed"] != b["passed"]], ["g22"]
        )
