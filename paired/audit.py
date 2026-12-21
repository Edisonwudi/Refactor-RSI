"""Read authoritative outputs. Never expose raw prompt transcripts or secrets."""
from pathlib import Path
import json, hashlib, collections, re, sys
from policy import PLAN, P


def read(p):
    return json.loads(p.read_text()) if p.exists() else {}


def inspect(r, *, policy_dir=P):
    path = Path(r["raw"]) / (r["id"] + r["arm"])
    dirs = list((path / "samples").glob("sample-*"))
    assert len(dirs) == 1
    folder = dirs[0]
    result = read(folder / "result.json")
    verify = read(folder / "verify.json")
    receipt = read(folder / "runner-final-receipt.json")
    info = read(folder / "sample.json")
    row = next(x for x in PLAN["rows"] if x["id"] == r["id"])
    assert (
        info["language"] == row["language"] and str(info["sample_id"]) == r["sample_id"]
    )
    if result:
        assert result["status"] == r["status"]
    if r["passed"]:
        assert (
            verify.get("accepted")
            and verify.get("success")
            and verify["status"] == "PASS"
        )
        if receipt:
            assert (
                receipt["canonical_accepted"] and receipt["canonical_status"] == "PASS"
            )
    tools = collections.Counter()
    tokens = 0
    for log in folder.glob("run*.events.jsonl"):
        for line in log.open(errors="replace"):
            try:
                event = json.loads(line)
            except ValueError:
                continue
            part = event.get("part", {})
            if event.get("type") == "tool_use":
                tools[part.get("tool", "unknown")] += 1
            if event.get("type") == "step_finish":
                tokens += part.get("tokens", {}).get("total", 0)
    sg = verify.get("smell_guard") or {}
    cg = verify.get("candidate_edit_guard") or {}
    bt = verify.get("build_test_guard") or {}
    text = "\n".join(f.read_text(errors="replace") for f in folder.glob("run*.log"))
    task = (folder / "task.txt").read_text() if (folder / "task.txt").exists() else ""
    if task and r["arm"] == "B":
        pol = read(policy_dir / (row["split"] + "-policy.json"))
        assert pol["patches"][r["id"][:2]]["advice"] in task, "policy not injected"
    if r["arm"] == "A":
        assert "RSI guidance" not in task
    data = {k: v for k, v in r.items() if k != "raw"}
    config = json.dumps(
        dict(
            overrides=info.get("effective_verification_commands"),
            sample_test=info.get("test_command"),
            image=row["image"],
            repo=PLAN["commit"],
            project=row["project"],
            mode=row["mode"],
        ),
        sort_keys=True,
    )
    config = re.sub(
        r"/tmp/opencode-refactor-worktrees/[^/]+/", "/tmp/worktree/", config
    )
    last = read(folder / "tool-activity.json")
    data.update(
        last_verifying=bool(last.get("formal_verification_active")),
        verify_started=bool(
            tools.get("smell_verify") or last.get("formal_verification_active")
        ),
        command_digest=hashlib.sha256(config.encode()).hexdigest(),
        target=info["location"],
        language=row["language"],
        split=row["split"],
        base=(verify.get("snapshot") or {}).get("base_commit"),
        receipt_status=receipt.get("canonical_status"),
        guard=sg.get("outcome"),
        production_diff=cg.get("has_production_diff"),
        build_test=bt.get("success"),
        final_infra=result.get("final_verify_infra_category"),
        failure=result.get("failure_category"),
        tools=dict(tools),
        tokens=tokens,
        throttles=text.count("速率限制"),
        quota=sum(text.count(k) for k in ["余额不足", "套餐额度", "额度已用完", "使用额度", "达到限额"]),
        task_injected="RSI guidance" in task,
        hashes={
            n: hashlib.sha256((folder / n).read_bytes()).hexdigest()
            for n in [
                "task.txt",
                "runner-final-receipt.json",
                "verify.json",
                "diff.patch",
                "result.json",
            ]
            if (folder / n).is_file()
        },
    )
    return data


if __name__ == "__main__":
    for f in sorted((P / "evidence").glob("*.json")):
        r = read(f)
        v = inspect(r)
        (P / "audit").mkdir(exist_ok=True)
        (P / "audit" / f.name).write_text(json.dumps(v, indent=2))
        print(
            f.stem,
            v["status"],
            v["guard"],
            v["failure"],
            v["tokens"],
            v["throttles"],
            v["quota"],
        )
