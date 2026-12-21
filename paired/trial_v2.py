"""Isolated v2 run on the exact original 18 test targets. Run under WSL."""
import concurrent.futures as cf
import argparse
import getpass
import hashlib
import json
from pathlib import Path
import sys
import audit
from prepare import SRC
from run import run, plan

HERE = Path(__file__).resolve().parent
D = HERE / "v2"
WORK = Path("/root/rsi-low9-v2")


def execute(row, arm, key, folder, work):
    E,A = folder/"evidence", folder/"audit"
    uid = row["id"] + arm
    if arm == 'B':
        from evolve import verify_stage
        verify_stage(work, SRC, row, folder)
    run(row, arm, key, workspace=work, evidence=E, prefix="rsi-v2-")
    result = json.loads((E / (uid + ".json")).read_text())
    if not Path(result["raw"]).resolve().is_relative_to(work.resolve()/uid):
        raise ValueError("foreign evidence directory")
    summary = audit.inspect(result, policy_dir=folder)
    assert summary["id"] == row["id"] and summary["arm"] == arm
    assert summary["target"] == row["location"] and summary["split"] == row["split"]
    assert summary["task_injected"] == (arm == "B")
    target = A / (uid + ".json")
    if target.exists():
        assert json.loads(target.read_text()) == summary
    else:
        target.write_text(json.dumps(summary, indent=2))
    if summary["quota"] or (not summary["tokens"] and not summary["tools"] and not summary["passed"]):
        raise RuntimeError(uid + " no usable model output or quota failure; check logs")


def main():
    if not __debug__:
        raise RuntimeError("Audit checks require assertions")
    parser=argparse.ArgumentParser()
    parser.add_argument("cmd",choices=("first","pair"))
    parser.add_argument("workers",type=int,choices=(1,2,3))
    parser.add_argument("ids",nargs="*")
    parser.add_argument("--split",choices=("train","test"),default="test")
    parser.add_argument("--workspace",type=Path,default=WORK)
    parser.add_argument("--folder",type=Path,default=D)
    args=parser.parse_args()
    work,folder=args.workspace,args.folder
    if work.resolve()==SRC.resolve().parent or folder.resolve()==HERE:
        raise ValueError("Use separate v2 directories")
    work.mkdir(exist_ok=True)
    for dest in [folder/"audit",folder/"evidence"]:
        dest.mkdir(exist_ok=True, parents=True)
    assert hashlib.sha256((SRC/"scripts/run_smell_dataset.py").read_bytes()).hexdigest() == json.loads((HERE/"test-policy.json").read_text())["base_sha256"]
    cmd,workers,ids=args.cmd,args.workers,args.ids
    rows = [r for r in plan["rows"] if r["split"]==args.split and (not ids or r["id"] in ids)]
    assert rows and (not ids or set(ids)=={r["id"] for r in rows})
    if cmd == "first":
        assert all(r["first"] == "A" for r in rows)
    else:
        from evolve import verify_stage
        for r in rows:
            verify_stage(work,SRC,r,folder)
    key = getpass.getpass("Coding Plan> ") if sys.stdin.isatty() else sys.stdin.readline().strip()
    assert len(key)>12
    def play(row):
        first = row["first"]
        execute(row, first, key,folder,work)
        if cmd == "pair":
            execute(row, "B" if first == "A" else "A", key,folder,work)
    with cf.ThreadPoolExecutor(max_workers=int(workers)) as pool:
        futures = [pool.submit(play,r) for r in rows]
        try:
            for f in cf.as_completed(futures):
                f.result()
        except BaseException:
            for f in futures:
                f.cancel()
            raise


if __name__ == "__main__":
    main()
