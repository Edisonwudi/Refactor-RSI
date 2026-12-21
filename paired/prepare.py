"""Prepare a frozen paired trial in WSL using the supplied original git archive."""
import csv, hashlib, json, shutil, subprocess, sys, zipfile
from pathlib import Path

ROOT = Path("/root/rsi-low9-v1")
SRC = ROOT / "source"
BASE = "https://open.bigmodel.cn/api/coding/paas/v4"
MODEL = "zhipuai-coding-plan/glm-5.3-flash"
VER = "fd2314e917aed945d1ea33360585bb2f78a13ee3"
STRATA = [
    ("c", "long_method", 19, 30),
    ("python", "god_class", 12, 30),
    ("java", "dead_code", 19, 30),
    ("cpp", "feature_envy", 20, 30),
    ("c", "god_class", 13, 30),
    ("java", "god_class", 9, 30),
    ("cpp", "dead_code", 6, 10),
    ("c", "feature_envy", 18, 30),
    ("cpp", "god_class", 13, 30),
]


def prepare(archive):
    root = ROOT
    root.mkdir(exist_ok=False)
    with zipfile.ZipFile(archive) as z:
        assert z.comment.decode() == VER
        assert (
            hashlib.sha256(Path(archive).read_bytes()).hexdigest()
            == "068399c2a5149ccfcc6462fa50ed5e3d281c89460257723c285b36739edcb866"
        )
        z.extractall(root)
        (root / z.namelist()[0]).rename(SRC)
        for item in z.infolist():
            if item.external_attr >> 16 & 0o111 and not item.is_dir():
                (SRC / Path(*Path(item.filename).parts[1:])).chmod(0o755)
    for p in SRC.rglob("*.sh"):
        p.chmod(0o755)
    rows = []
    for i, (lang, smell, k, n) in enumerate(STRATA):
        folder = "java/delivery_schema" if lang == "java" else "nonjava/" + lang
        (file,) = (SRC / "dataset" / folder).glob(smell + "*.csv")
        image = subprocess.check_output(
            [
                "docker",
                "image",
                "inspect",
                "edisonwd/autorefactor-" + lang + ":acceptance-v1",
                "--format",
                "{{.Id}}",
            ],
            text=True,
        ).strip()
        with file.open(encoding="utf-8-sig", newline="") as f:
            data = list(csv.DictReader(f))
        assert len(data) == n
        seen = set()
        for d in data:
            project = d["project_name"]
            if project in seen:
                continue
            j = len(seen)
            seen.add(project)
            rows.append(
                dict(
                    id=f"g{i+1}{j}",
                    language=lang,
                    smell=smell,
                    historical=[k, n],
                    dataset=str(file.relative_to(SRC)),
                    project=project,
                    sample=d["sample_id"],
                    location=d["location"],
                    image=image,
                    mode=d.get("verification_mode") or "project_full",
                    split="train" if j == 0 else "test",
                    first="A" if not j or (i + j) % 2 else "B",
                )
            )
            if len(seen) == 3:
                break
        assert len(seen) == 3
    payload = dict(commit=VER, model=MODEL, deadline=600, reserve=130, rows=rows)
    (root / "plan.json").write_text(json.dumps(payload, indent=2))
    shutil.copy2(root / "plan.json", Path(__file__).with_name("plan.json"))
    for r in rows:
        print(r["id"], r["language"], r["smell"], r["sample"], r["project"], r["mode"])


if __name__ == "__main__":
    prepare(sys.argv[1])
