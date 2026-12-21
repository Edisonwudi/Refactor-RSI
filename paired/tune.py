"""GEPA adapter for actual OpenCode jobs. Run on Windows. Resume from completed jobs."""
import getpass, json, os, sys, subprocess, time, argparse
from pathlib import Path
from policy import P, PLAN, GROUPS, PRIORITY, validate
from launch import start

sys.path.insert(0, str(P.parent))
import gepa
from gepa.core.adapter import EvaluationBatch
from gepa.utils.stop_condition import MaxCandidateProposalsStopper
from coding_plan import suggest

rows = list(GROUPS.values())
distro = "mini-refactor-fresh"
BASE = {"rules": "original"}


def load(p):
    return json.loads(p.read_text(encoding="utf8"))


def wsl(file, *args):
    path = P / file
    name = "/mnt/" + path.drive[0].lower() + path.as_posix()[2:]
    subprocess.run(["wsl", "-d", distro, "--exec", "python3", name, *args], check=True)


def record(name, obj):
    p = P / name
    if p.exists():
        if load(p) != obj:
            raise ValueError("record conflict " + name)
        return
    p.write_text(json.dumps(obj, indent=2), encoding="utf8")


class Paired:
    propose_new_texts = None

    def __init__(self, key, workers):
        self.key = key
        self.workers = workers
        self.cache = {}
        self.proposed = None

    def evaluate(self, batch, candidate, capture_traces=False):
        assert all(r["split"] == "train" for r in batch)
        arm = "A" if candidate == BASE else "B"
        if arm not in self.cache:
            if arm == "B":
                assert self.proposed == candidate
                wsl("policy.py", "train", validate(candidate["rules"]))
                if start(["train", "B", self.workers], self.key):
                    raise RuntimeError("incomplete B training jobs")
            wsl("audit.py")
            info = {
                r["id"]: load(P / "audit" / (r["id"] + arm + ".json")) for r in rows
            }
            assert all(x["split"] == "train" and x["arm"] == arm for x in info.values())
            self.cache[arm] = info
        samples = [self.cache[arm][r["id"]] for r in batch]
        return EvaluationBatch(
            outputs=samples,
            scores=[float(s["passed"]) for s in samples],
            trajectories=samples if capture_traces else None,
        )

    def make_reflective_dataset(self, candidate, eval_batch, components_to_update):
        signals = []
        for d in sorted(eval_batch.trajectories, key=lambda x: x["id"]):
            signals.append(
                {
                    k: d[k]
                    for k in [
                        "id",
                        "language",
                        "smell",
                        "status",
                        "guard",
                        "production_diff",
                        "build_test",
                        "duration_seconds",
                        "failure",
                        "tools",
                        "throttles",
                    ]
                }
            )
        return {"rules": signals}

    def propose(self, candidate, reflective_dataset, components_to_update):
        assert candidate == BASE
        signal = reflective_dataset["rules"]
        assert [x["id"] for x in signal] == [r["id"] for r in rows]
        path = P / "proposal.json"
        if path.exists():
            saved = load(path)
            assert saved["input"] == signal
            self.proposed = saved["candidate"]
        else:
            prompt = (
                "You are improving OpenCode refactoring policy. Read the nine anonymized training outcomes below. "
                "Each row gets a language- and smell-specific repair checklist. Select an extra priority "
                "for each row to maximize final acceptance on a DIFFERENT project of the same group. "
                "F is time to first useful edit, G is residual target closure, B is compatibility. "
                "The budget is 470 seconds for edits then 130 seconds for final validation. "
                'Do not call tools. Return only one JSON object with field "rules" containing a string of '
                "exactly nine letters from F,G,B in g10,g20,g30,g40,g50,g60,g70,g80,g90 order, no separators. "
                + json.dumps(PRIORITY)
                + " Training observations: "
                + json.dumps(signal)
            )
            output, model, tokens = suggest(self.key, "glm-5.3-flash", prompt)
            code = validate(output["rules"].replace(",", "").upper())
            self.proposed = {"rules": code}
            record(
                "proposal.json",
                dict(input=signal, candidate=self.proposed, model=model, tokens=tokens),
            )
        return self.proposed


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", default="3", choices=["1", "2", "3"])
    ap.add_argument("--wait", action="store_true")
    ap.add_argument("--test", action="store_true")
    args = ap.parse_args()
    key = getpass.getpass("KEY> ")
    deadline = time.monotonic() + 2400
    while not all((P / "evidence" / (r["id"] + "A.json")).exists() for r in rows):
        if not args.wait or time.monotonic() > deadline:
            raise RuntimeError("Incomplete train A cases")
        time.sleep(8)
    adapter = Paired(key, args.workers)
    opt = gepa.optimize(
        seed_candidate=BASE,
        trainset=rows,
        valset=rows,
        adapter=adapter,
        custom_candidate_proposer=adapter.propose,
        skip_perfect_score=False,
        reflection_minibatch_size=9,
        candidate_selection_strategy="current_best",
        seed=17,
        stop_callbacks=[MaxCandidateProposalsStopper(1)],
        max_metric_calls=45,
        raise_on_exception=True,
    )
    assert adapter.proposed and "B" in adapter.cache
    # Evaluate the generated treatment irrespective of in-sample improvement.
    # Do not substitute control for the proposed treatment if GEPA rejects it.
    chosen = adapter.proposed
    record(
        "freeze.json",
        dict(
            original=BASE,
            treatment=chosen,
            gepa_best=opt.best_candidate,
            train_pass={
                k: sum(r["passed"] for r in v.values())
                for k, v in adapter.cache.items()
            },
            train_scores=opt.val_aggregate_scores,
            train_ids=[r["id"] for r in rows],
        ),
    )
    wsl("policy.py", "test", chosen["rules"])
    if args.test:
        if start(["test", "pair", args.workers], key):
            raise RuntimeError("incomplete test")
        wsl("audit.py")


if __name__ == "__main__":
    main()
