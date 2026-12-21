"""Deterministic, non-executing AST experiments against the original detector."""
import ast
import copy
import hashlib
import sys
from collections import Counter
from pathlib import Path
from dataclasses import dataclass

RULES = ["merge", "guard", "exit", "extract"]
BASE = ["merge", "guard", "exit"]
TRAIN = {"semantic_detector.py", "analysis.py", "run_smell_dataset.py"}
DEV = {"source_layout.py"}


def bind(root):
    global detector, threshold
    sys.path.insert(0, str(root / "runtime/python"))
    from smell_core import analysis

    detector = analysis
    threshold = analysis.nonjava_finding_threshold("python", "nested_complexity", 5)
    assert threshold == 5
    assert Path(analysis.__file__).resolve().is_relative_to(root.resolve())
    assert depth(ast.parse("def probe():\n    if x:\n        if y: pass").body[0]) == 2


def depth(fn):
    body = ast.unparse(fn.body)
    return detector.estimate_nesting_depth(
        detector.SourceSnippet(1, len(body.splitlines()), "", body), "python"
    )


@dataclass
class Task:
    path: str
    line: int
    before: int
    fn: ast.FunctionDef
    sha: str

    @property
    def split(self):
        f = Path(self.path).name
        return "train" if f in TRAIN else "dev" if f in DEV else "test"


def discover(root):
    bind(root)
    for prefix in ["runtime/python", "scripts"]:
        for p in sorted((root / prefix).rglob("*.py")):
            data = p.read_bytes()
            tree = ast.parse(data.decode("utf-8-sig"))
            for fn in ast.walk(tree):
                if not isinstance(fn, ast.FunctionDef):
                    continue
                if (
                    sum(
                        isinstance(n, (ast.If, ast.While, ast.For, ast.ExceptHandler))
                        for n in ast.walk(fn)
                    )
                    < threshold
                ):
                    continue
                d = depth(fn)
                if d >= threshold:
                    yield Task(
                        p.relative_to(root).as_posix(),
                        fn.lineno,
                        d,
                        fn,
                        hashlib.sha256(data).hexdigest(),
                    )


def walk(n):
    yield n
    for item in ast.iter_child_nodes(n):
        if not isinstance(
            item, (ast.FunctionDef, ast.ClassDef, ast.AsyncFunctionDef, ast.Lambda)
        ):
            yield from walk(item)


def names(n):
    return Counter(t.id for t in ast.walk(n) if isinstance(t, ast.Name))


def extractable(fn, piece):
    # A closure can only write names private to this region. Reject dynamic scope,
    # early exits, ambiguous bindings and any value that might escape.
    forbidden = (
        ast.Return,
        ast.Yield,
        ast.YieldFrom,
        ast.Await,
        ast.Nonlocal,
        ast.Global,
        ast.Import,
        ast.ImportFrom,
        ast.FunctionDef,
        ast.ClassDef,
        ast.Lambda,
        ast.AsyncFunctionDef,
        ast.NamedExpr,
        ast.Match,
        ast.Delete,
    )
    if any(
        isinstance(n, forbidden) or isinstance(n, ast.ExceptHandler) and n.name
        for n in ast.walk(piece)
    ):
        return False
    if any(
        isinstance(n, ast.Name)
        and n.id in {"locals", "eval", "exec", "vars", "super", "dir", "_rsi_step"}
        or isinstance(n, ast.arg)
        and n.arg == "_rsi_step"
        for n in ast.walk(fn)
    ):
        return False
    outside = names(fn) - names(piece)
    reserved = {n.arg for n in ast.walk(fn) if isinstance(n, ast.arg)}
    reserved |= {
        n.name
        for n in ast.walk(fn)
        if isinstance(n, (ast.FunctionDef, ast.ClassDef, ast.ExceptHandler))
    }
    stores = {
        n.id
        for n in ast.walk(piece)
        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)
    }
    if stores & (set(outside) | reserved):
        return False
    return (
        sum(
            isinstance(n, (ast.If, ast.For, ast.While, ast.ExceptHandler))
            for n in ast.walk(piece)
        )
        >= 2
    )


def options(fn, rule):
    # A policy ranks operations. Each operation enumerates one-site edits.
    for idx, node in enumerate(walk(fn)):
        if rule == "merge":
            if not (
                isinstance(node, ast.If)
                and not node.orelse
                and len(node.body) == 1
                and isinstance(node.body[0], ast.If)
                and not node.body[0].orelse
            ):
                continue
            inner = node.body[0]
            replacement = [
                ast.If(ast.BoolOp(ast.And(), [node.test, inner.test]), inner.body, [])
            ]
        elif rule == "guard":
            if not isinstance(node, (ast.For, ast.While)):
                continue
            last = node.body[-1]
            if (
                not isinstance(last, ast.If)
                or last.orelse
                or not any(
                    isinstance(n, (ast.If, ast.For, ast.While))
                    for n in ast.walk(last)
                    if n is not last
                )
            ):
                continue
            new = copy.copy(node)
            new.body = (
                node.body[:-1]
                + [ast.If(ast.UnaryOp(ast.Not(), last.test), [ast.Continue()], [])]
                + last.body
            )
            replacement = [new]
        elif rule == "exit":
            if not (
                isinstance(node, ast.If)
                and node.orelse
                and isinstance(
                    node.body[-1], (ast.Return, ast.Raise, ast.Break, ast.Continue)
                )
            ):
                continue
            replacement = [ast.If(node.test, node.body, [])] + node.orelse
        else:
            if not isinstance(
                node, (ast.If, ast.For, ast.While, ast.Try)
            ) or not extractable(fn, node):
                continue
            helper = ast.parse("def _rsi_step(): pass").body[0]
            helper.body = [node]
            replacement = [helper, ast.parse("_rsi_step()").body[0]]
        # Splice only an entire statement. Compiling catches break/continue
        # crossing the helper boundary. Inlining must recover the exact AST.
        parent = next(
            (
                seq
                for par in walk(fn)
                for _, seq in ast.iter_fields(par)
                if isinstance(seq, list) and node in seq
            ),
            None,
        )
        if parent is None:
            continue
        start = parent.index(node)
        new_fn, seq, changes = copy.deepcopy((fn, parent, replacement))
        seq[start : start + 1] = changes
        ast.fix_missing_locations(new_fn)
        try:
            src = ast.unparse(new_fn)
            compile(src, "<candidate>", "exec")
            parsed = ast.parse(src).body[0]
            if ast.dump(parsed) != ast.dump(new_fn):
                continue
            if rule == "extract":
                restored, part = copy.deepcopy((new_fn, seq))
                part[start : start + 2] = part[start].body
                assert ast.dump(restored) == ast.dump(fn)
                helper_depth = depth(changes[0])
                if helper_depth >= threshold:
                    continue
            else:
                helper_depth = 0
            d = depth(parsed)
            if d and d < depth(fn):
                yield (
                    max(d, helper_depth),
                    len(list(ast.walk(node))),
                    node.lineno,
                    d,
                    helper_depth,
                    src,
                )
        except (SyntaxError, ValueError):
            continue


def prepare(task):
    task.choices = {r: min(options(task.fn, r), default=None) for r in RULES}
    return task


def apply(task, rules):
    for r in rules:
        opt = task.choices[r]
        if opt:
            return r, opt
    return "none", (task.before, 0, 0, task.before, 0, None)


def result(task, rules):
    op, (d, _, line, target, helper, _) = apply(task, rules)
    return dict(
        function=task.fn.name,
        path=task.path,
        line=task.line,
        sha256=task.sha,
        split=task.split,
        operation=op,
        edited_line=line,
        before=task.before,
        target=target,
        helper=helper,
        after=d,
        cleared=d < threshold,
        alternatives={r: o[0] if o else None for r, o in task.choices.items()},
    )
