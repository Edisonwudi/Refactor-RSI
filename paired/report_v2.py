"""Validate paired receipts, then write a reproducible v2 experiment report."""
import argparse
import collections
import csv
import json
from pathlib import Path
import statistics
from evolve import D, PLAN, P, read, digest, validate, context, advice
from report import LANG, SMELL, summary


def require(condition, label):
    if not condition:
        raise ValueError("evidence check failed: "+label)


def observations(folder=D, split="test", parent=None):
    meta = read(folder/(split+"-policy.json"))
    require(meta["plan_digest"] == digest(PLAN), "manifest")
    require(meta["training_digest"] == digest(read(folder/"training.json")), "training trace")
    results=[]
    for row in PLAN["rows"]:
        if row["split"] != split:
            continue
        key=row["id"]
        group=key[:2]
        rec=read(folder/"proposals"/(group+".json"))
        patch=meta["patches"][group]
        ctx=context(group,folder,parent)
        require(rec["input_digest"] == digest(ctx), key+" training only")
        obj=validate(rec["proposal"],ctx["original"])
        require(patch["proposal_digest"] == digest(rec) and patch["advice"] == advice(obj),key+" policy")
        pair=[]
        for arm in "AB":
            uid=key+arm
            raw=read(folder/"evidence"/(uid+".json"))
            a=read(folder/"audit"/(uid+".json"))
            require(raw["id"]==key and a["arm"]==arm and a["split"]==split,uid)
            require(all(a[k]==v for k,v in raw.items() if k!="raw"),uid+" evidence")
            for field,rkey in (("target","location"),("project_name","project"),("language","language"),
                               ("smell","smell"),("verification_mode","mode"),("sample_id","sample")):
                require(a[field]==row[rkey],uid+" "+field)
            require(a["task_injected"] == (arm=="B"),uid+" injection")
            require(a["receipt_status"]==a["status"],uid+" receipt")
            require(a["passed"]==(a["status"]=="PASS" and a["accepted"].lower()=="true"),uid+" pass")
            if a["passed"]:
                require(a["guard"]=="passed" and a["production_diff"] and a["build_test"],uid+" gates")
            pair.append(a)
        a,b=pair
        require(a["command_digest"]==b["command_digest"] and a["agent"]==b["agent"],key+" commands")
        if a["base"] and b["base"]:
            require(a["base"]==b["base"],key+" revision")
        require(a["hashes"]["task.txt"]!=b["hashes"]["task.txt"],key+" task")
        results.append((row,a,b))
    require(len(results)==(18 if split=="test" else 9), "sample count")
    return results


def telemetry(arm):
    return dict(status=dict(collections.Counter(a["status"] for a in arm)),
        verified=sum(bool(a["verify_started"]) for a in arm),
        timeout_before_verify=sum(a["status"]=="OPENCODE_TIMEOUT" and not a["verify_started"] for a in arm),
        timeout_verifying=sum(a["status"]=="OPENCODE_TIMEOUT" and a["last_verifying"] for a in arm),
        throttled=sum(a["throttles"]>0 for a in arm),quota=sum(a["quota"]>0 for a in arm),
        median=statistics.median(float(a["duration_seconds"]) for a in arm))


def report(folder=D,split="test",parent=None):
    pairs=observations(folder,split,parent)
    out=folder/("results" if split=="test" else "train-results")
    out.mkdir(exist_ok=True)
    stats=summary(pairs)
    n=stats["pairs"]
    stats["telemetry"]={label:telemetry([p[i] for p in pairs]) for i,label in enumerate("AB",1)}
    groups=[]
    for g in sorted({r["id"][:2] for r,_,_ in pairs}):
        x=[p for p in pairs if p[0]["id"][:2]==g]
        row=x[0][0]
        groups.append(dict(group=g, language=LANG[row["language"]],smell=SMELL[row["smell"]],
            projects=[r["project"] for r,_,_ in x],historical=row["historical"],**summary(x)))
    meta=read(folder/(split+"-policy.json"))
    verification=read(folder/(split+"-verification.json"))
    require(verification["policy_digest"]==digest(meta),"policy freeze")
    for row,a,b in pairs:
        task=verification["paired"][row["id"]]
        require(task["guidance_digest"]==digest(meta["patches"][row["id"][:2]]["advice"]), "guidance hash")
    (out/"summary.json").write_text(json.dumps(dict(summary=stats,groups=groups,
        policy_digest=digest(meta)),indent=2,ensure_ascii=False)+"\n",encoding="utf8")
    with (out/"逐样本对照.csv").open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.writer(f)
        names={"status":"终态","passed":"正式通过","duration_seconds":"总秒数","verify_started":"观察到验证",
            "production_diff":"源码变动","guard":"原告警","build_test":"构建测试","termination_reason":"停止原因",
            "throttles":"限流记录数","task_injected":"策略注入","tokens":"记录用量"}
        w.writerow(["编号","语言","异味","项目","样本号","验证模式","先运行","配对变化"]+
                   [arm+"_"+v for arm in "AB" for v in names.values()]+["目标","验证配置摘要"])
        for r,a,b in pairs:
            diff=int(b["passed"])-int(a["passed"])
            change={1:"转为成功",-1:"转为失败",0:"均通过" if a["passed"] else "均未通过"}[diff]
            w.writerow([r["id"],LANG[r["language"]],SMELL[r["smell"]],r["project"],r["sample"],
                        r["mode"],r["first"],change]+[arm[k] for arm in (a,b) for k in names]+[r["location"],a["command_digest"]])
    def rate(k):return f"{k}/{n}（{k/n:.2%}）"
    def projects(change):
        return "、".join(r["project"]+"（"+r["id"]+"）" for r,a,b in pairs if int(b["passed"])-int(a["passed"])==change) or "无"
    a,b=(stats["telemetry"][k] for k in "AB")
    lines=[
        "# 自主修订重构策略的配对实验","",
        f"原流程 A 通过 {rate(stats['A'])}，新版 RSI B 通过 {rate(stats['B'])}，相差 **{stats['delta_pp']:+.2f} 个百分点**。",
        "",
        f"从未通过转为通过的任务有 {stats['wins']} 个，从通过转为未通过的有 {stats['losses']} 个。两组都通过 {stats['both_pass']} 个，都未通过 {stats['both_fail']} 个。配对变化的双侧精确 McNemar 检验 p = {stats['exact_p']:.4f}。",
        "",
        "## 逐组结果","","|语言|异味|历史成功率|本次项目|原流程 A|新版 B|",
        "|---|---|---:|---|---:|---:|"]
    for g in groups:
        k,total=g["historical"]
        lines.append(f"|{g['language']}|{g['smell']}|{k/total:.2%}|{'、'.join(g['projects'])}|{g['A']}/{g['pairs']}|{g['B']}/{g['pairs']}|")
    lines.extend(["","## 配对变化","","- 转为通过的项目为 "+projects(1)+"。","- 转为未通过的项目为 "+projects(-1)+"。",
        "","## 执行过程","","|指标|原流程 A|新版 B|","|---|---:|---:|"])
    for key,desc in [("verified","有验证调用记录"),("timeout_before_verify","超时且无验证调用记录"),
                     ("timeout_verifying","超时且最后记录仍在验证"),("throttled","出现模型限流的任务"),
                     ("quota","出现额度提示的任务"),("median","总耗时中位数（秒）")]:
        lines.append(f"|{desc}|{a[key]:g}|{b[key]:g}|")
    lines.extend(["","## 口径与局限","",
        "- 策略生成从每组首个调优项目的两份旧轨迹提炼经验，改写清单、重构步骤与失败修复建议。原流程与候选使用同一版代码、镜像、模型、时限和原始终验。每条 600 秒，其中预留终验 130 秒。超时按原运行器最终状态计分。",
        "- 按同一目标配对。原流程不附加指导，新版仅在原任务指令后追加检查清单、有序步骤与恢复建议。以 PASS、accepted 和正式验收证据交叉核对。",])
    if split=="test":
        legacy=read(P/"results"/"paired-results.json")["test"]
        lines.extend([
            "- 每组两个测试项目，与该组的调优项目分开。先后顺序各占一半。本组目标曾用于上一轮试验，属于固定样本复测，其他异味组可能使用相同项目。前 3 条原流程任务与策略生成部分并行，测试记录没有进入提案输入。",
            f"- 上一轮原流程 {legacy['A']}/{legacy['pairs']}、固定清单版 {legacy['B']}/{legacy['pairs']}，仅作历史参考。这一轮重新运行两臂，未将跨轮差异归因于策略。",
            "- 每个组合只有两对结果，模型随机性、并发、构建耗时和服务限流都可能影响结果。无法用本次结果认定单组达到 70% 或推算整个领域数据集的成功率。候选没有自动替换主流程。"])
    else:
        lines.append("- 这是调优样本成绩，只用于修订候选，不计入测试成绩。")
    lines.extend(["","## 结果发生变化的任务","","|项目|策略|首次写入事件（秒）|首次验证事件（秒）|验证后写入次数|正式终态|","|---|---|---:|---:|---:|---|"])
    for row,a,b in pairs:
        if a["passed"] == b["passed"]:
            continue
        for arm,result in (("A",a),("B",b)):
            t=verification["paired"][row["id"]]["events"][arm]
            values=[str(t[k]) if t[k] is not None else "—" for k in ("first_edit_event","first_check_event","edits_after_check")]
            lines.append("|"+"|".join([row["project"],arm]+values+[result["status"]])+"|")
    lines.extend(["","时间从首条带时间戳的事件起算。写入事件只统计 edit、write 与 apply_patch，验证事件只统计 smell_verify 的工具事件。横线表示事件未记录或无法计算。事件时间不等于工具启动时间。未观察到智能体验证调用时，运行器仍可能独立完成终验。",""])
    (out/"对照实验报告.md").write_text("\n".join(lines),encoding="utf8")
    print(json.dumps(stats,ensure_ascii=False))
    return stats


if __name__=="__main__":
    ap=argparse.ArgumentParser()
    ap.add_argument("--folder",type=Path,default=D)
    ap.add_argument("--split",default="test",choices=("train","test"))
    ap.add_argument("--parent",type=Path)
    opts=ap.parse_args()
    report(opts.folder,opts.split,opts.parent)
