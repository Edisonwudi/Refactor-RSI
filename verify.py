"""Check both edited holdout functions in a disposable copy of the trusted source."""
import ast
import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from engine import discover, prepare, apply, result


def guard_check(root):
    cmd = [
        sys.executable,
        "-B",
        str(root / "scripts/self_check_feature_envy_feedback.py"),
    ]
    return subprocess.check_output(cmd, cwd=root, text=True, timeout=90).strip()


def cache_function(root):
    path = root / "scripts/build_envy_name_dataset.py"
    tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    fn = next(
        n for n in tree.body if getattr(n, "name", "") == "_rebase_cached_project_roots"
    )
    scope = {"Path": Path}
    exec(compile(ast.Module(body=[fn], type_ignores=[]), str(path), "exec"), scope)
    return scope[fn.name]


def cache_check(old, new):
    count = 0
    for project in [
        None,
        {},
        5,
        {"warn": None},
        {"warn": []},
        {"warn": [{}, 3, {"id": 1}, "bad"]},
        {"a": [{"project_root": "old"}], "b": [{}, {}]},
    ]:
        for roots in [{}, {"py": Path("root")}, {"py": Path("src"), "c": Path("csrc")}]:
            for other in [None, {"lib": {"test": [{}]}}]:
                a = {"py": {"app": project}, "c": other, "skip": {}}
                b = copy.deepcopy(a)
                assert old(a, roots) == new(b, roots) and a == b
                count += 1
    return count


def main():
    src, out = [Path(s).resolve() for s in sys.argv[1:]]
    report = json.loads((out / "report.json").read_text())
    policy = report["policies"]["rsi"]["rules"].split(",")
    targets = [prepare(t) for t in discover(src) if t.split == "test"]
    assert [result(t, policy) for t in targets] == [
        r for r in report["samples"]["rsi"] if r["split"] == "test"
    ]
    with tempfile.TemporaryDirectory() as td:
        dest = Path(td)
        for sub in ("runtime/python", "scripts"):
            shutil.copytree(
                src / sub,
                dest / sub,
                ignore=shutil.ignore_patterns("__pycache__", ".venv"),
            )
        original = guard_check(dest)
        old = cache_function(dest)
        edited = []
        for t in targets:
            _, opt = apply(t, policy)
            if not opt[-1]:
                continue
            path = dest / t.path
            lines = path.read_text(encoding="utf-8-sig").splitlines(keepends=True)
            assert t.fn.col_offset == 0 and not t.fn.decorator_list
            lines[t.line - 1 : t.fn.end_lineno] = [opt[-1] + "\n"]
            compile("".join(lines), t.path, "exec")
            path.write_text("".join(lines), encoding="utf-8")
            edited.append(t.fn.name)
        assert sorted(edited) == [
            "_rebase_cached_project_roots",
            "run_build_test_guard",
        ], "update regression coverage for any different edits"
        updated = guard_check(dest)
        assert original == updated and "PASS" in updated
        n = cache_check(old, cache_function(dest))
        evidence = dict(
            changed=edited,
            guard_before=original,
            guard_after=updated,
            cache_equivalence_cases=n,
        )
        (out / "regression.json").write_text(json.dumps(evidence, indent=2))
        print(evidence)


if __name__ == "__main__":
    main()
