"""One isolated Docker process per original sample. No API key in argv or Docker metadata."""
from prepare import ROOT, SRC, BASE, MODEL
import concurrent.futures as cf
import csv, json, os, subprocess, sys, time, re
from pathlib import Path

P = Path(__file__).resolve().parent
plan = json.loads((P / "plan.json").read_text())
assert plan == json.loads((ROOT / "plan.json").read_text())
assert plan["model"] == MODEL
out = P / "evidence"
out.mkdir(exist_ok=True)


def run(row, arm, secret, *, workspace=ROOT, evidence=out, prefix="rsi9-"):
    uid = row["id"] + arm
    if (evidence / (uid + ".json")).exists():
        return
    root = workspace / uid
    root.mkdir(exist_ok=True)
    attempt = root / str(time.time_ns())
    attempt.mkdir()
    lang = row["language"]
    entry = (
        "run-mounted-opencode-agent" if lang == "java" else "run-mounted-smell-refactor"
    )
    mounts = ["-v", f"{SRC}:/agent-src:ro", "-v", f"{attempt}:/runs"]
    if arm == "B":
        strategy = (
            workspace
            / "policy"
            / ("train" if row["split"] == "train" else "test")
            / (row["id"][:2] + ".py")
        )
        assert strategy.exists()
        mounts.extend(["-v", f"{strategy}:/agent-src/scripts/run_smell_dataset.py:ro"])
    cmd = [
        "docker",
        "run",
        "-i",
        "--name",
        prefix + uid.lower(),
        "--rm",
        "--pull=never",
        "--cpus=4",
        "--memory=3700m",
        *mounts,
        "--entrypoint",
        "bash",
        row["image"],
        "-c",
        "IFS= read -r SMELL_OPENCODE_API_KEY; export SMELL_OPENCODE_API_KEY; exec /usr/local/bin/"
        + entry
        + ' "$@"',
        "runner",
        "--dataset",
        "/agent-src/" + row["dataset"],
        "--sample-id",
        row["sample"],
        "--model",
        MODEL,
        "--opencode-api-key-env",
        "SMELL_OPENCODE_API_KEY",
        "--opencode-base-url",
        BASE,
        "--agent",
        "java-refactor-agent" if lang == "java" else "smell-refactor-agent",
        "--run-name",
        uid,
        "--sample-deadline",
        str(plan["deadline"]),
        "--final-verify-reserve",
        str(plan["reserve"]),
    ]
    print("start", uid, flush=True)
    proc = subprocess.run(
        cmd,
        input=secret + "\n",
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    log = proc.stdout.replace(secret, "[redacted]")
    (attempt / "driver.log").write_text(log)
    f = attempt / uid / "results.csv"
    results = list(csv.DictReader(f.open())) if f.exists() else []
    if len(results) != 1:
        print("infra", uid, proc.returncode, log[-650:], flush=True)
        raise RuntimeError(uid + " incomplete")
    r = results[0]
    assert (
        r["sample_id"] == row["sample"]
        and r["smell"] == row["smell"]
        and r["project_name"] == row["project"]
    )
    assert r["verification_mode"] == row["mode"]
    result = {
        k: r[k]
        for k in [
            "sample_id",
            "smell",
            "project_name",
            "verification_mode",
            "agent",
            "status",
            "resolution",
            "accepted",
            "progress",
            "termination_reason",
            "opencode_failure_category",
            "verify_returncode",
            "duration_seconds",
            "opencode_returncode",
            "opencode_timed_out",
        ]
    }
    result.update(
        id=row["id"],
        arm=arm,
        raw=str(attempt),
        passed=(r["status"] == "PASS" and r["accepted"].lower() == "true"),
    )
    (evidence / (uid + ".json")).write_text(json.dumps(result, indent=2))
    print("done", uid, r["status"], r["termination_reason"], flush=True)
    return result


def main():
    key = sys.stdin.readline().strip()
    assert len(key) > 12
    phase, arm, workers = sys.argv[1:4]
    assert phase in ("train", "test")
    rows = [
        r
        for r in plan["rows"]
        if r["split"] == phase and (not sys.argv[4:] or r["id"] in sys.argv[4:])
    ]

    def execute(row):
        a = row["first"]
        if arm in ("A", "B"):
            run(row, arm, key)
        else:
            run(row, a, key)
            run(row, "A" if a == "B" else "B", key)

    with cf.ThreadPoolExecutor(max_workers=int(workers)) as pool:
        list(pool.map(execute, rows))


if __name__ == "__main__":
    main()
