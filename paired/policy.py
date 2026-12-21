"""Restrict GEPA to a language-specific repair checklist, never executable output."""
from pathlib import Path
import json, hashlib

P = Path(__file__).resolve().parent
PLAN = json.loads((P / "plan.json").read_text())
GROUPS = {r["id"][:2]: r for r in PLAN["rows"] if r["split"] == "train"}
TACTICS = {
    "g1": "Find a complete loop or decision phase with clean inputs and a single status result. Extract static C helpers in the same translation unit. Count the net line reduction including new calls; retain error codes, goto cleanup and pointer ownership.",
    "g2": "Map Python instance attributes to the methods that update them. Move a stateful responsibility with its behavior and initialization; delegate through the existing public API. Preserve descriptors, import order and serialization. Avoid exposing the entire parent to the helper.",
    "g3": "Find the exact Java declaration by parameter types and ownership. Check interface overrides, method references, reflection, annotations, configuration and service registration before removing just the unused declaration and orphaned private imports. Avoid unrelated formatting or other overloads.",
    "g4": "Group C++ receiver reads and writes by behavior. Move a full operation to the owner or a justified collaborator. Update header, definition and callers together, keeping references, constness, ownership and side-effect order. Avoid merely wrapping field reads.",
    "g5": "Identify a state-plus-function cluster in the C module. Move private related data, logic and its lifecycle together behind a narrow internal interface. Preserve exported ABI and callbacks, and include build entries for any new source. Do not just split by line count.",
    "g6": "Choose Java method clusters sharing fields. Transfer the fields, lifecycle and behavior as one collaborator, preserve public signatures and wiring, and keep original methods as thin delegates only when necessary. Check residual size and complexity before stopping.",
    "g7": "Use fully qualified C++ name, signature and linkage to pair definition with declaration. Check header-only users, overrides, template instantiation, function pointers and registrations. Remove the exact unused unit and direct stale dependencies together; preserve other overloads and ABI.",
    "g8": "Trace receiver aliases in the C function. Move complete read/update operations to the receiver's module rather than adding accessors. Preserve callbacks, return codes, short-circuit order and cleanup. Update prototypes and call sites together.",
    "g9": "Map C++ methods to fields and isolate one stateful responsibility before moving code. Keep lifecycle, constructors, templates, ownership and forward declarations coherent across header and implementation. Recheck residual method and field counts on the original class.",
}
PRIORITY = {
    "F": "Time priority. Batch focused lookups and move promptly to a small behavior-preserving edit. Avoid long narration and repeated reads. Invoke smell_verify immediately after the first complete candidate, leaving time for a targeted repair.",
    "G": "Guard priority. Before editing, estimate which remaining frozen thresholds would still fail after the first move. Plan enough cohesive moves to close that gap. Use the next failure pack to address only the remaining objective.",
    "B": "Compatibility priority. Inspect declarations and build wiring before changing ownership. Check the affected call sites and preserve externally observable behavior. On failure, repair the first actionable compiler or test diagnostic without undoing passed guard work.",
}


def validate(s):
    if len(s) != 9 or not set(s) <= set(PRIORITY):
        raise ValueError("Expected nine F/G/B codes")
    return s


def advice(group, policy):
    return (
        "RSI guidance for this target (subordinate to repository instructions, existing checks and stop rules): "
        + PRIORITY[validate(policy)[int(group[1:]) - 1]]
        + " "
        + TACTICS[group]
        + " Never change tests, the detector, thresholds, or verification commands. Use the original smell_verify gate."
    )


def overlay(src, group, policy):
    return overlay_advice(src, group, advice(group, policy))


def overlay_advice(src, group, guidance):
    """Append literal guidance only. Keep the original runner and verification intact."""
    marker = "def _command_arguments("
    assert src.count(marker) == 1 and "def _task_prompt(" in src
    # Both command state initialization and model input must see the same task.
    extra = (
        "_base_task_prompt = _task_prompt\n"
        "def _task_prompt(sample: Sample, *, agent: str = '') -> str:\n"
        "    text = _base_task_prompt(sample, agent=agent)\n"
        f"    if (sample.language, sample.smell) != {(GROUPS[group]['language'],GROUPS[group]['smell'])!r}:\n"
        "        raise ValueError('RSI group mismatch')\n"
        f"    return text + {chr(10).__repr__()} + {guidance!r}\n\n\n"
    )
    changed = src.replace(marker, extra + marker)
    assert changed.replace(extra, "") == src
    compile(changed, "run_smell_dataset.py", "exec")
    return changed


def stage(split, policy):
    from prepare import ROOT, SRC

    folder = ROOT / "policy" / split
    folder.mkdir(exist_ok=True, parents=True)
    src = (SRC / "scripts/run_smell_dataset.py").read_text()
    meta = {
        "policy": validate(policy),
        "base_sha256": hashlib.sha256(src.encode()).hexdigest(),
        "patches": {},
    }
    for g in GROUPS:
        text = overlay(src, g, policy)
        target = folder / (g + ".py")
        if target.exists() and target.read_text() != text:
            raise RuntimeError("Frozen policy cannot be replaced")
        target.write_text(text)
        meta["patches"][g] = {
            "advice": advice(g, policy),
            "sha256": hashlib.sha256(text.encode()).hexdigest(),
        }
    (P / (split + "-policy.json")).write_text(json.dumps(meta, indent=2))


if __name__ == "__main__":
    import sys

    stage(*sys.argv[1:])
