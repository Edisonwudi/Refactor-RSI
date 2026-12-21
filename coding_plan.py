"""Use the supported OpenCode CLI and isolate its config and session storage."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

BASE = "https://open.bigmodel.cn/api/coding/paas/v4"
PROVIDER = "zhipuai-coding-plan"


def suggest(key, model, prompt, *, structured=False):
    binary = shutil.which("opencode")
    if not binary:
        raise RuntimeError("OpenCode CLI required")
    model_id = PROVIDER + "/" + model
    config = {
        "provider": {
            PROVIDER: {
                "name": "Zhipu AI Coding Plan",
                "npm": "@ai-sdk/openai-compatible",
                "options": {
                    "baseURL": BASE,
                    "apiKey": "{env:ZHIPU_API_KEY}",
                    "timeout": 75000,
                },
                "models": {
                    model: {"name": model, "limit": {"context": 128000, "output": 4096}}
                },
            }
        },
        "enabled_providers": [PROVIDER],
        "model": model_id,
        "small_model": model_id,
        "permission": {"*": "deny"},
        "share": "disabled",
        "autoupdate": False,
    }
    with tempfile.TemporaryDirectory() as temp:
        env = {
            k: v for k, v in os.environ.items() if not k.upper().startswith("OPENCODE_")
        }
        for k in (
            "XDG_CONFIG_HOME",
            "XDG_CACHE_HOME",
            "XDG_DATA_HOME",
            "XDG_STATE_HOME",
        ):
            env[k] = str(Path(temp) / k)
        env.update(
            OPENCODE_CONFIG_CONTENT=json.dumps(config),
            ZHIPU_API_KEY=key,
            OPENCODE_DISABLE_AUTOUPDATE="1",
            OPENCODE_DISABLE_PROJECT_CONFIG="1",
            OPENCODE_DISABLE_MODELS_FETCH="1",
            OPENCODE_DISABLE_CLAUDE_CODE="1",
        )
        args = [
            binary,
            "run",
            "--pure",
            "--format",
            "json",
            "--model",
            model_id,
            "--title",
            "Refactoring policy revision" if structured else "Python refactoring policy review",
        ]
        result = subprocess.run(
            args,
            cwd=temp,
            env=env,
            input=prompt,
            capture_output=True,
            encoding="utf8",
            errors="replace",
            timeout=125,
        )
        text, errors, usage = [], [], 0
        for line in result.stdout.splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            part = event.get("part", {})
            if event.get("type") == "text":
                text.append(part.get("text", ""))
            elif event.get("type") == "error":
                errors.append(
                    str(
                        event.get("error", {})
                        .get("data", {})
                        .get("message", "OpenCode failed")
                    )
                )
            elif event.get("type") == "step_finish":
                tokens = part.get("tokens", {})
                usage += tokens.get("total") or sum(
                    tokens.get(k, 0) for k in ["input", "output", "reasoning"]
                )
        if errors or not text or result.returncode:
            message = (
                " ".join(errors) or result.stderr or "No OpenCode reply"
            ).replace(key, "[redacted]")
            raise RuntimeError(
                re.sub(r"[A-Za-z0-9_.-]{26,}", "[redacted]", message)[:320]
            )
        if structured:
            body = "".join(text).strip()
            body = re.sub(r"^\x60{3}(?:json)?\s*|\s*\x60{3}$", "", body)
            if key in body:
                raise ValueError("Unexpected secret in proposal")
            try:
                return json.loads(body), model, usage
            except ValueError:
                raise ValueError("Expected one JSON document") from None
        match = re.search(
            r'\{\s*"rules"\s*:\s*(?:"[^"]*"|\[[^\]]*\])\s*\}', "".join(text)
        )
        if not match:
            raise ValueError("No valid rule proposal from OpenCode")
        rules = json.loads(match.group())["rules"]
        if isinstance(rules, list):
            rules = ",".join(rules)
        return {"rules": rules.replace(" ", "")}, model, usage
