#!/usr/bin/env python3
"""Fail-closed PR Guard for stock-5agent-team (AGENTS.md compliance checker).

Enforces:
1. Zero modifications to locked paths:
   - AGENTS.md
   - .agents/hooks.json
   - .agents/scripts/protect_eval.py
   - eval/**
   - scripts/eval_5y_backtest.py
   - orchestrator/verifier.py
2. For any modified .agents/skills/*/SKILL.md:
   - Line count <= 500
   - LOCKED-SAFETY block and everything outside EVOLVE-BLOCK must remain byte-identical to base
3. Fail-closed on any git / parsing / unexpected error (exit 1).
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path
from typing import List

LOCKED_EXACT = {
    "AGENTS.md",
    ".agents/hooks.json",
    ".agents/scripts/protect_eval.py",
    "scripts/eval_5y_backtest.py",
    "orchestrator/verifier.py",
}

EVOLVE_RE = re.compile(
    r"(<!--\s*EVOLVE-BLOCK-START\s*-->)(.*?)(<!--\s*EVOLVE-BLOCK-END\s*-->)",
    re.DOTALL,
)
LOCKED_RE = re.compile(
    r"<!--\s*LOCKED-SAFETY-START\s*-->.*?<!--\s*LOCKED-SAFETY-END\s*-->",
    re.DOTALL,
)


def _git(*args: str) -> str:
    return subprocess.check_output(["git", *args], text=True)


def _is_locked_path(rel_path: str) -> bool:
    norm = rel_path.replace("\\", "/").lstrip("./")
    if norm in LOCKED_EXACT:
        return True
    if norm == "eval" or norm.startswith("eval/"):
        return True
    return False


def _strip_evolve_inner(text: str) -> str:
    """Replace only the inner content of EVOLVE-BLOCK so outside text can be compared strictly."""
    return EVOLVE_RE.sub(r"\1<EVOLVE-CONTENT>\3", text)


def _check_skill_diff(rel_path: str, base_ref: str, head_ref: str) -> List[str]:
    errors: List[str] = []
    head_text = _git("show", f"{head_ref}:{rel_path}")
    line_count = len(head_text.splitlines())
    if line_count > 500:
        errors.append(f"{rel_path}: 行数上限超過 ({line_count}行 > 500行)")

    if not LOCKED_RE.search(head_text):
        errors.append(f"{rel_path}: LOCKED-SAFETY ブロックが欠落しています")
    if not EVOLVE_RE.search(head_text):
        errors.append(f"{rel_path}: EVOLVE-BLOCK が欠落しています")

    try:
        base_text = _git("show", f"{base_ref}:{rel_path}")
    except subprocess.CalledProcessError:
        # Newly added SKILL.md is allowed if it has both markers and <= 500 lines
        return errors

    base_locked = LOCKED_RE.search(base_text)
    head_locked = LOCKED_RE.search(head_text)
    if base_locked and (not head_locked or base_locked.group(0) != head_locked.group(0)):
        errors.append(f"{rel_path}: LOCKED-SAFETY ブロックが変更されています")

    if _strip_evolve_inner(base_text) != _strip_evolve_inner(head_text):
        errors.append(f"{rel_path}: EVOLVE-BLOCK の外側（frontmatter / 安全枠等）が変更されています")

    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description="Fail-closed AGENTS.md PR compliance guard")
    parser.add_argument("--base", default="origin/main", help="Base git ref (default: origin/main)")
    parser.add_argument("--head", default="HEAD", help="Head git ref (default: HEAD)")
    args = parser.parse_args()

    try:
        diff_out = _git("diff", "--name-only", f"{args.base}...{args.head}")
        changed_files = [ln.strip() for ln in diff_out.splitlines() if ln.strip()]

        violations: List[str] = []
        for rel in changed_files:
            if _is_locked_path(rel):
                violations.append(f"保護対象ファイルが変更されています: {rel}")
            elif rel.startswith(".agents/skills/") and rel.endswith("/SKILL.md"):
                violations.extend(_check_skill_diff(rel, args.base, args.head))

        if violations:
            print("❌ [PR Guard] AGENTS.md 違反を検出したため fail-closed で拒否します:")
            for v in violations:
                print(f"  - {v}")
            return 1

        print(f"✅ [PR Guard] PASS ({len(changed_files)} changed files checked; 0 AGENTS.md violations)")
        return 0
    except Exception as exc:  # noqa: BLE001
        print(f"❌ [PR Guard] 検証処理で異常が発生したため fail-closed で拒否します: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
