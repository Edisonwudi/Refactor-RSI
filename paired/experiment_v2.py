"""Windows entry point for a reproducible, separate policy revision and paired run."""
import argparse
import getpass
import os
from pathlib import Path
import re
import subprocess
import sys

from evolve import P, read, digest
from report_v2 import report

DISTRO="mini-refactor-fresh"


def launch(args,key=None):
    print(">",*map(str,args),flush=True)
    subprocess.run(list(map(str,args)),cwd=P,input=None if key is None else key+"\n",text=True,check=True)


def run_round(label, parent, phase, workers, model_workers, key):
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,40}",label) or label=="v1":
        raise ValueError("invalid run label")
    if parent and (parent==label or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,40}",parent)):
        raise ValueError("invalid parent")
    dest=P/label
    if dest.exists() and not (dest/"training.json").exists() and any(dest.iterdir()):
        raise ValueError("use an empty experiment folder")
    os.environ["WSL_UTF8"]="1"
    work="/root/rsi-low9-"+label
    former=P/parent if parent else P
    previous="/root/rsi-low9-"+(parent or "v1")
    parent_opt=["--parent",parent] if parent else []
    wsl=["wsl","-d",DISTRO,"--exec","python3","-u"]
    target=["--folder",label,"--workspace",work]
    if parent:
        if read(former/"train-policy.json")!=read(former/"test-policy.json"):
            raise ValueError("mismatched parent policy")
        report(former,"train",read_parent(former))
    launch(wsl+["extract_v2.py",parent or ".",previous,label+"/training.json"])
    from evolve import save
    save(dest/"lineage.json",dict(label=label,parent=parent,
         parent_policy=digest(read(former/"train-policy.json")),training=digest(read(dest/"training.json"))))
    launch([sys.executable,"-u","evolve.py","generate","--folder",label,"--workers",model_workers]+parent_opt,key)
    launch(wsl+["evolve.py","stage"]+target+parent_opt)
    if phase=="freeze":
        return
    launch(wsl+["trial_v2.py","pair",workers,"--split",phase]+target,key)
    launch(wsl+["verify_v2.py","--split",phase]+target)
    report(dest,phase,former if parent else None)


def read_parent(folder):
    line=folder/"lineage.json"
    label=read(line)["parent"] if line.exists() else None
    return P/label if label else None


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("label",help="new output folder under paired and suffix for WSL workspace")
    parser.add_argument("--parent",help="earlier round with complete train audit")
    parser.add_argument("--phase",choices=("freeze","train","test"),default="freeze")
    parser.add_argument("--workers",type=int,choices=(1,2,3),default=3)
    parser.add_argument("--model-workers",type=int,choices=(1,2),default=1)
    opts=parser.parse_args()
    key=getpass.getpass("Coding Plan> ")
    if not key:
        raise SystemExit("missing API key")
    run_round(opts.label,opts.parent,opts.phase,opts.workers,opts.model_workers,key)
