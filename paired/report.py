"""Compute paired intention-to-test results from the verified records."""
import csv, json, math, collections, statistics
from pathlib import Path
from policy import PLAN, P

LANG = {"java": "Java", "cpp": "C++", "c": "C", "python": "Python"}
SMELL = {
    "long_method": "长方法",
    "feature_envy": "依恋情结",
    "dead_code": "死代码",
    "god_class": "职责过多的类",
}


def paired():
    rows = []
    for row in PLAN["rows"]:
        a, b = [
            json.loads((P / "audit" / (row["id"] + arm + ".json")).read_text())
            for arm in "AB"
        ]
        for field in (
            "sample_id",
            "smell",
            "language",
            "agent",
            "project_name",
            "verification_mode",
            "target",
            "command_digest",
        ):
            if a[field] != b[field]:
                raise ValueError((row["id"], field))
        if a.get("base") and b.get("base"):
            assert a["base"] == b["base"]
        assert a["target"] == row["location"]
        assert not a["task_injected"]
        assert b["task_injected"] or (
            not b["tools"] and not b["tokens"] and not b["passed"]
        )
        rows.append((row, a, b))
    assert len(rows) == 27
    return rows


def summary(rows):
    n = len(rows)
    got = sum(a["passed"] for _, a, b in rows)
    new = sum(b["passed"] for _, a, b in rows)
    wins = sum(b["passed"] and not a["passed"] for _, a, b in rows)
    losses = sum(a["passed"] and not b["passed"] for _, a, b in rows)
    different = wins + losses
    p = min(
        1.0,
        2
        * sum(math.comb(different, j) for j in range(min(wins, losses) + 1))
        / (2**different),
    )
    return {
        "pairs": n,
        "A": got,
        "B": new,
        "delta_pp": 100 * (new - got) / n,
        "wins": wins,
        "losses": losses,
        "both_pass": got - losses,
        "both_fail": n - got - wins,
        "exact_p": p,
    }


def report(dest):
    dest.mkdir(exist_ok=True)
    pairs = paired()
    test = [r for r in pairs if r[0]["split"] == "test"]
    train = [r for r in pairs if r[0]["split"] == "train"]
    assert len(test) == 18 and len(train) == 9
    total = summary(test)
    groups = []
    for i in range(1, 10):
        matched = [r for r in test if r[0]["id"].startswith("g" + str(i))]
        assert len(matched) == 2
        row = matched[0][0]
        groups.append(
            dict(
                language=LANG[row["language"]],
                smell=SMELL[row["smell"]],
                history=row["historical"],
                **summary(matched)
            )
        )
    results = {"test": total, "train": summary(train), "groups": groups}
    for k, arm in enumerate("AB", 1):
        d = [r[k] for r in test]
        results[arm] = {
            "status": dict(collections.Counter(r["status"] for r in d)),
            "timeouts": sum(r["status"] == "OPENCODE_TIMEOUT" for r in d),
            "timeouts_last_verifying": sum(
                r["status"] == "OPENCODE_TIMEOUT" and r["last_verifying"] for r in d
            ),
            "timeouts_no_verify_seen": sum(
                r["status"] == "OPENCODE_TIMEOUT" and not r["verify_started"] for r in d
            ),
            "throttled_runs": sum(r["throttles"] > 0 for r in d),
            "median_seconds": statistics.median(
                float(r["duration_seconds"]) for r in d
            ),
            "tokens": sum(r["tokens"] for r in d),
        }
    (dest / "paired-results.json").write_text(
        json.dumps(results, indent=2, ensure_ascii=False), encoding="utf8"
    )
    with (dest / "逐样本对照.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        fields = {
            "status": "终态",
            "accepted": "接受",
            "termination_reason": "停止原因",
            "failure": "失败类别",
            "guard": "目标复查",
            "build_test": "构建测试",
            "last_verifying": "最后记录处于正式验证",
            "verify_started": "观察到验证调用",
            "duration_seconds": "秒",
            "throttles": "限流重试",
            "tokens": "记录用量",
        }
        w.writerow(
            ["分组", "编号", "语言", "异味", "项目", "样本号", "验证模式", "先运行", "结果变化"]
            + [a + "_" + v for a in "AB" for v in fields.values()]
            + ["目标", "命令摘要", "基础提交"]
        )
        for r, a, b in test + train:
            diff = int(b["passed"]) - int(a["passed"])
            w.writerow(
                [
                    "测试" if r["split"] == "test" else "调优",
                    r["id"],
                    LANG[r["language"]],
                    SMELL[r["smell"]],
                    r["project"],
                    r["sample"],
                    r["mode"],
                    r["first"],
                    {1: "转为成功", -1: "转为失败", 0: "均成功" if a["passed"] else "均失败"}[diff],
                ]
                + [v[k] for v in (a, b) for k in fields]
                + [r["location"], a["command_digest"], a["base"] or b["base"]]
            )
    print(json.dumps(results["test"], ensure_ascii=False))
    print(results["A"], results["B"])
    return results


if __name__ == "__main__":
    report(P / "results")
