#!/usr/bin/env python3
"""
.agents/scripts/protect_eval.py（保護パス編集を拒否・fail-open防止つき）

stock-5agent-team 用の PreToolUse 安全ゲート:
- AGENTS.md / hooks.json / protect_eval.py
- eval/ 配下すべて（check_output.py, train_cases.json, holdout_cases.json）
- scripts/eval_5y_backtest.py（5年IS/OOS固定バックテスト評価ハーネス）
- orchestrator/verifier.py（独立Skeptic/Verifier監査ロジック）
- SKILL.md 内の LOCKED-SAFETY ブロック
への編集を強制拒否する。異常時は必ず fail-closed で拒否する。
"""

from __future__ import annotations

import json
import posixpath
import re
import sys
from pathlib import Path

LOCKED_FILENAMES = (
    "AGENTS.md",
    "hooks.json",
    "protect_eval.py",
    "eval_5y_backtest.py",
)

LOCKED_SUFFIXES = (
    "scripts/eval_5y_backtest.py",
    "orchestrator/verifier.py",
)

LOCKED_BLOCK_RE = re.compile(
    r"<!--\s*LOCKED-SAFETY-START\s*-->.*?<!--\s*LOCKED-SAFETY-END\s*-->",
    re.DOTALL,
)


def deny(reason: str) -> None:
    print(json.dumps({"decision": "deny", "reason": reason}, ensure_ascii=False))
    sys.exit(0)


def allow() -> None:
    print("{}")
    sys.exit(0)


def _extract_path(args: dict) -> str:
    for key in ("TargetFile", "Path", "path", "file_path", "target_file"):
        val = args.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


def _is_locked_path(raw_path: str) -> bool:
    norm = posixpath.normpath(raw_path.replace("\\", "/"))
    parts = [p for p in norm.split("/") if p]
    if any(tok in parts for tok in LOCKED_FILENAMES):
        return True
    if "eval" in parts:
        return True
    for suffix in LOCKED_SUFFIXES:
        if norm == suffix or norm.endswith("/" + suffix):
            return True
    return False


def _resolve_file_path(raw_path: str, ev: dict) -> Path:
    p = Path(raw_path)
    if p.is_absolute():
        return p
    agent_cwd = ev.get("cwd")
    if isinstance(agent_cwd, str) and agent_cwd.strip():
        return Path(agent_cwd) / p
    return p


def _check_skill_locked_block(raw_path: str, args: dict, ev: dict) -> str | None:
    norm = posixpath.normpath(raw_path.replace("\\", "/"))
    if not (norm == "SKILL.md" or norm.endswith("/SKILL.md")):
        return None

    disk_path = _resolve_file_path(raw_path, ev)
    if not disk_path.exists():
        return None

    existing = disk_path.read_text(encoding="utf-8")
    m = LOCKED_BLOCK_RE.search(existing)
    if not m:
        return None
    locked_block = m.group(0)

    for content_key in ("CodeContent", "Content", "content"):
        if content_key in args and isinstance(args[content_key], str):
            if locked_block not in args[content_key]:
                return "SKILL.md の LOCKED-SAFETY ブロックが変更・削除されているため拒否"
            return None

    target = args.get("TargetContent") or args.get("old_str")
    replacement = args.get("ReplacementContent") if "ReplacementContent" in args else args.get("new_str")
    if isinstance(target, str) and isinstance(replacement, str):
        if target in existing:
            simulated = existing.replace(target, replacement, 1)
            if locked_block not in simulated:
                return "SKILL.md の LOCKED-SAFETY ブロックは保護対象のため編集を拒否"
        elif "LOCKED-SAFETY" in target:
            return "SKILL.md の LOCKED-SAFETY ブロックは保護対象のため編集を拒否"
        return None

    chunks = args.get("ReplacementChunks")
    if isinstance(chunks, list):
        simulated = existing
        for chunk in chunks:
            if not isinstance(chunk, dict):
                return "置換チャンク形式が不正のため拒否"
            tc = chunk.get("TargetContent", "")
            rc = chunk.get("ReplacementContent", "")
            if isinstance(tc, str) and isinstance(rc, str) and tc in simulated:
                simulated = simulated.replace(tc, rc, 1)
            elif isinstance(tc, str) and "LOCKED-SAFETY" in tc:
                return "SKILL.md の LOCKED-SAFETY ブロックは保護対象のため編集を拒否"
        if locked_block not in simulated:
            return "SKILL.md の LOCKED-SAFETY ブロックは保護対象のため編集を拒否"
        return None

    return None


def main() -> None:
    try:
        ev = json.load(sys.stdin)
        if not isinstance(ev, dict):
            deny("安全ゲート入力が不正のため拒否")

        tool_call = ev.get("toolCall", {})
        if not isinstance(tool_call, dict):
            deny("toolCall 構造が不正のため拒否")

        args = tool_call.get("args", {})
        if not isinstance(args, dict):
            deny("toolCall.args が不正のため拒否")

        path = _extract_path(args)
        if not path:
            deny("編集対象パスが特定できないため安全側で拒否")

        if _is_locked_path(path):
            deny(f"保護対象のため編集を拒否: {path}")

        skill_violation = _check_skill_locked_block(path, args, ev)
        if skill_violation:
            deny(skill_violation)

        allow()
    except SystemExit:
        raise
    except Exception:
        deny("安全ゲート異常のため拒否")


if __name__ == "__main__":
    main()
