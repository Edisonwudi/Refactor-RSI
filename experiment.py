"""GEPA adapter for constrained recursive improvement of refactoring rules."""
import argparse
import getpass
import json
import os
import urllib.request
import urllib.error
from pathlib import Path
import gepa
from gepa.core.adapter import EvaluationBatch
from gepa.utils.stop_condition import MaxCandidateProposalsStopper
from engine import BASE, RULES, discover, prepare, result, apply
import ast
import difflib

MODEL = "glm-5.3-flash"
URL = "https://open.bigmodel.cn/api/paas/v4/chat/completions"
SEED = {"rules": ",".join(BASE)}
ROUNDS = 2


def parse(c):
    rules = c["rules"].split(",")
    if not rules or len(set(rules)) != len(rules) or not set(rules) <= set(RULES):
        raise ValueError("invalid policy")
    return rules


class Adapter:
    propose_new_texts = None

    def evaluate(self, batch, candidate, capture_traces=False):
        rows = [result(t, parse(candidate)) for t in batch]
        scores = [
            0.9 * int(r["cleared"]) + 0.1 * (1 - r["after"] / r["before"]) for r in rows
        ]
        return EvaluationBatch(
            outputs=rows, scores=scores, trajectories=rows if capture_traces else None
        )

    def make_reflective_dataset(self, candidate, eval_batch, components_to_update):
        return {
            "rules": [
                {k: r[k] for k in ("before", "after", "operation", "alternatives")}
                for r in eval_batch.trajectories
            ]
        }


class Proposer:
    def __init__(self, out, replay, offline, coding_plan=False):
        self.coding_plan = coding_plan
        self.offline = offline
        self.error = None
        self.log = []
        self.out = out
        self.replay = replay
        if not replay and not offline:
            self.key = os.environ.get("ZHIPU_API_KEY") or getpass.getpass("KEY> ")

    def request(self, info):
        prompt = (
            "Optimize a one-edit Python refactoring policy. The first applicable operation wins. "
            "Allowed operations: merge nested ifs (merge), loop guard (guard), remove else after exit (exit), "
            "extract local helper (extract). Each alternative reports its maximum depth including helpers. "
            "null means inapplicable. A pass requires max depth <5. Maximize passes then reduce depth. "
            "Use only these traces. Improve upon prior attempts; if optimal try a different ranking retaining performance. "
            'Return only JSON {"rules":"comma-separated unique operations with no spaces"}. Input: '
            + json.dumps(info)
        )
        if self.coding_plan:
            from coding_plan import suggest

            return suggest(
                self.key,
                MODEL,
                prompt + " Rank all four operations exactly once. Do not call tools.",
            )
        body = dict(
            model=MODEL,
            messages=[{"role": "user", "content": prompt}],
            max_tokens=2048,
            reasoning_effort="low",
            response_format={"type": "json_object"},
        )
        req = urllib.request.Request(
            URL,
            json.dumps(body).encode(),
            {"Authorization": "Bearer " + self.key, "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=100) as response:
                data = json.load(response)
        except urllib.error.HTTPError as exc:
            error = json.load(exc).get("error", {})
            raise RuntimeError(
                (
                    exc.code,
                    error.get("code"),
                    str(error.get("message", "")).replace(self.key, "***")[:150],
                )
            ) from None
        if data["model"].lower() != MODEL:
            raise ValueError("Unexpected model " + data["model"])
        proposal = json.loads(data["choices"][0]["message"]["content"])
        if isinstance(proposal["rules"], list):
            proposal["rules"] = ",".join(proposal["rules"])
        return (
            {"rules": proposal["rules"].replace(" ", "")},
            data["model"],
            data["usage"].get("total_tokens"),
        )

    @staticmethod
    def greedy(candidate, traces, prior):
        # One insertion or relocation per step. A tie favours the largest depth
        # reduction on the full training batch, then a compact rule list.
        parent = parse(candidate)

        def score(order):
            ds = [
                next(
                    (
                        r["alternatives"][op]
                        for op in order
                        if r["alternatives"][op] is not None
                    ),
                    r["before"],
                )
                for r in traces
            ]
            return (sum(d < 5 for d in ds), -sum(ds), -len(order))

        choices = []
        for op in RULES:
            rest = [k for k in parent if k != op]
            for i in range(len(rest) + 1):
                order = rest[:i] + [op] + rest[i:]
                if order != parent and {"rules": ",".join(order)} not in prior:
                    choices.append(order)
        return {"rules": ",".join(max(choices, key=score))}

    def __call__(self, candidate, reflective_dataset, components_to_update):
        info = dict(
            current=candidate,
            trials=[r["proposal"] for r in self.log],
            traces=reflective_dataset["rules"],
        )
        if self.replay:
            rec = self.replay[len(self.log)]
            assert rec["input"] == info, "detector feedback differs from recorded trace"
            new, model, tokens = rec["proposal"], rec["model"], rec["tokens"]
        elif self.offline:
            new = self.greedy(candidate, info["traces"], info["trials"])
            model, tokens = None, 0
        else:
            if self.error:
                raise RuntimeError(self.error)
            try:
                new, model, tokens = self.request(info)
            except Exception as exc:
                self.error = str(exc)
                raise
        parse(new)
        self.log.append(dict(input=info, proposal=new, model=model, tokens=tokens))
        (self.out / "proposals.json").write_text(
            json.dumps(self.log, indent=2), encoding="utf8"
        )
        return new


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("source", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--replay", type=Path)
    mode.add_argument("--offline", action="store_true")
    mode.add_argument("--live", action="store_true")
    mode.add_argument("--coding-plan", action="store_true")
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=False)
    replay = json.loads(args.replay.read_text()) if args.replay else None
    if args.replay and len(replay) != ROUNDS:
        raise ValueError("invalid replay count")
    tasks = list(discover(args.source.resolve()))
    train, dev, test = [
        [t for t in tasks if t.split == k] for k in ["train", "dev", "test"]
    ]
    assert [len(train), len(dev), len(test)] == [
        4,
        2,
        4,
    ], "expected frozen source snapshot"
    for t in train + dev:
        prepare(t)
    proposer = Proposer(args.out, replay, args.offline, args.coding_plan)
    opt = gepa.optimize(
        seed_candidate=SEED,
        trainset=train,
        valset=dev,
        adapter=Adapter(),
        custom_candidate_proposer=proposer,
        candidate_selection_strategy="current_best",
        skip_perfect_score=False,
        reflection_minibatch_size=len(train),
        seed=17,
        stop_callbacks=[MaxCandidateProposalsStopper(ROUNDS)],
        max_metric_calls=40,
        raise_on_exception=True,
    )
    selected = opt.best_candidate

    def passes(c, group):
        return [result(t, parse(c))["cleared"] for t in group]

    if any(a and not b for a, b in zip(passes(SEED, dev), passes(selected, dev))):
        selected = SEED
    if proposer.error or len(proposer.log) != ROUNDS:
        raise RuntimeError(proposer.error or "GEPA did not complete both proposals")
    (args.out / "frozen.json").write_text(json.dumps(selected, indent=2))
    for t in test:
        prepare(t)
    policies = {
        "baseline": SEED,
        "rsi": selected,
        "extract_last": {"rules": ",".join(RULES)},
        "extract_only": {"rules": "extract"},
    }
    rows = {
        label: [result(t, parse(policy)) for t in tasks]
        for label, policy in policies.items()
    }
    summary = {
        label: {
            k: sum(r["cleared"] for r in rs if r["split"] == k)
            for k in ["train", "dev", "test"]
        }
        for label, rs in rows.items()
    }
    report = dict(
        mode="replay"
        if replay
        else (
            "offline"
            if args.offline
            else ("opencode-coding-plan" if args.coding_plan else "live")
        ),
        policies=policies,
        candidates=opt.candidates,
        dev_scores=opt.val_aggregate_scores,
        counts=summary,
        samples=rows,
    )
    (args.out / "report.json").write_text(json.dumps(report, indent=2))
    for label in ["baseline", "rsi"]:
        diff = []
        for t in tasks:
            _, opt = apply(t, parse(policies[label]))
            if opt[-1]:
                name = t.path + "#" + t.fn.name
                diff.extend(
                    difflib.unified_diff(
                        (ast.unparse(t.fn) + "\n").splitlines(True),
                        (opt[-1] + "\n").splitlines(True),
                        fromfile="before/" + name,
                        tofile="after/" + name,
                    )
                )
        (args.out / (label + ".diff")).write_text("".join(diff), encoding="utf8")
    print(selected, summary)


if __name__ == "__main__":
    main()
