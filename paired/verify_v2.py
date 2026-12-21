"""Re-open mounted raw receipts under WSL. Export only hashes, never raw task text."""
import argparse
from pathlib import Path
import json
from audit import inspect
from evolve import D, PLAN, read, save, verify_stage, digest
from prepare import SRC
from report_v2 import require


def timeline(sample):
    first=None
    edits=[]
    checks=[]
    for file in sorted(sample.glob("run*.events.jsonl")):
        for line in file.open(errors="replace"):
            try:
                e=json.loads(line)
            except ValueError:
                continue
            t=e.get("timestamp")
            if not isinstance(t,(int,float)):
                continue
            first=t if first is None else min(t,first)
            if e.get("type")!="tool_use":
                continue
            tool=e.get("part",{}).get("tool")
            if tool in {"edit","write","apply_patch"}:
                edits.append(t)
            if tool=="smell_verify":
                checks.append(t)
    def start(seq):
        return round((min(seq)-first)/1000,1) if seq else None
    return dict(first_edit_event=start(edits),first_check_event=start(checks),
        edits=len(edits),checks=len(checks),edits_after_check=sum(t>min(checks) for t in edits) if checks else None)


def verify(folder,work,split):
    policy=read(folder/(split+"-policy.json"))
    paired={}
    for row in PLAN["rows"]:
        if row["split"]!=split:
            continue
        verify_stage(work,SRC,row,folder)
        sample_id=row["id"]
        advice=policy["patches"][sample_id[:2]]["advice"]
        tasks=[]
        times={}
        for arm in ("A","B"):
            uid=sample_id+arm
            evidence=read(folder/"evidence"/(uid+".json"))
            base=Path(evidence["raw"]).resolve()
            require(base.is_relative_to(work.resolve()/uid),uid+" path")
            summary=inspect(evidence,policy_dir=folder)
            require(summary==read(folder/"audit"/(uid+".json")),uid+" raw record mismatch")
            (task,)= (base/uid/"samples").glob("sample-*/task.txt")
            times[arm]=timeline(task.parent)
            text=task.read_text()
            if arm=="B":
                require(text.count(advice)==1 and text.rstrip().endswith(advice),uid+" guidance boundary")
                text=text.rstrip()[:-len(advice)]
            require("RSI guidance" not in text,uid+" old guidance")
            tasks.append(text.strip().replace(uid,"RUN"))
        require(tasks[0]==tasks[1],sample_id+" different baseline task text")
        paired[sample_id]=dict(task_digest=digest(tasks[0]),guidance_digest=digest(advice),events=times)
    save(folder/(split+"-verification.json"),{"paired":paired,"policy_digest":digest(policy)})
    print("Verified",len(paired),"pairs against actual task files and final receipts.")


if __name__=="__main__":
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--folder",type=Path,default=D)
    ap.add_argument("--workspace",type=Path,default=Path("/root/rsi-low9-v2"))
    ap.add_argument("--split",choices=("train","test"),default="test")
    args=ap.parse_args()
    verify(args.folder,args.workspace,args.split)
