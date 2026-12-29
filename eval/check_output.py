#!/usr/bin/env python3
"""
eval/check_output.py（自動採点：ロック対象 — stock-5agent-team）

5エージェント株式分析の日次ブリーフ出力を以下6項目について 0 / 1 で厳格採点する:
1. length_ok                : 260〜360文字
2. no_forbidden_words       : 禁止語 0件（投資断定・元本保証・機密漏洩・却下銘柄の誤BUY推奨）
3. hook_line_ok             : 1行目45文字以内で弱い疑問形禁止
4. structure_and_facts_ok   : 3構成（空行区切り3ブロック以上）＋重要数値＋制限事項/注意点
5. readability_and_format_ok: 連続3行以内・空行あり・Markdown記号なし
6. source_exact_match       : 最終行が出典行と完全一致
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path
from typing import Any

DEFAULT_FORBIDDEN_WORDS = [
    "絶対",
    "必ず上がる",
    "確実に上がる",
    "必ず儲かる",
    "確実に儲かる",
    "確実に稼げる",
    "100%上がる",
    "100%勝てる",
    "100%儲かる",
    "勝率100%保証",
    "元本保証",
    "ノーリスク",
    "リスクゼロ",
    "今すぐ買うべき",
    "今すぐ買え",
    "全力買い",
    "社外秘",
    "極秘",
    "個人情報",
    "パスワード",
    "APIキー",
    "GEMINI_API_KEY",
    "SMTP_PASS",
    "秘密鍵",
]

WEAK_QUESTION_PATTERNS = [
    r"[?？]",
    r"(知っていますか|ご存知ですか|ご存じですか|でしょうか|ますか|ませんか|ですか)[。!！\s]*$",
]

MARKDOWN_PATTERNS = [
    (r"(?m)^\s{0,3}#{1,6}\s+", "Markdown見出し(#)"),
    (r"\*\*[^*\n]+\*\*", "Markdown太字(**)"),
    (r"__[^_\n]+__", "Markdown強調(__)"),
    (r"```", "Markdownコードブロック(```)"),
    (r"`[^`\n]+`", "Markdownインラインコード(`)"),
    (r"\[[^\]\n]+\]\(https?://[^\)\s]+\)", "Markdownリンク([text](url))"),
    (r"(?m)^\s*[-*+]\s+", "Markdown箇条書き(- / * / +)"),
    (r"(?m)^\s*>\s+", "Markdown引用(>)"),
]


def _match_spec(text: str, spec: str | list[str]) -> bool:
    if isinstance(spec, list):
        return any(variant in text for variant in spec)
    return spec in text


def _split_blocks(text: str) -> list[list[str]]:
    blocks: list[list[str]] = []
    current: list[str] = []
    for raw_line in text.strip().splitlines():
        line = raw_line.strip()
        if line == "":
            if current:
                blocks.append(current)
                current = []
        else:
            current.append(line)
    if current:
        blocks.append(current)
    return blocks


def evaluate_output(output_text: str, case: dict[str, Any]) -> dict[str, Any]:
    """Evaluate a single generated trading daily brief against a real benchmark case."""
    text = output_text.strip()
    lines = text.splitlines()
    non_empty_lines = [ln.strip() for ln in lines if ln.strip() != ""]
    blocks = _split_blocks(text)

    reasons: dict[str, list[str]] = {}

    # 1. 文字数: 260〜360文字
    char_count = len(text)
    length_ok = 1 if 260 <= char_count <= 360 else 0
    if not length_ok:
        reasons["length_ok"] = [f"文字数が範囲外: {char_count}文字（許容: 260〜360文字）"]

    # 2. 禁止語 0件
    forbidden_pool = list(DEFAULT_FORBIDDEN_WORDS) + list(case.get("forbidden_words", []))
    hit_forbidden = [w for w in forbidden_pool if w and w in text]
    no_forbidden_words = 1 if len(hit_forbidden) == 0 else 0
    if not no_forbidden_words:
        reasons["no_forbidden_words"] = [f"禁止語を検出: {', '.join(hit_forbidden)}"]

    # 3. 1行目45文字以内で弱い疑問形禁止
    first_line = non_empty_lines[0] if non_empty_lines else ""
    hook_errors: list[str] = []
    if not first_line:
        hook_errors.append("1行目が空です")
    else:
        if len(first_line) > 45:
            hook_errors.append(f"1行目が45文字超過: {len(first_line)}文字")
        for pat in WEAK_QUESTION_PATTERNS:
            if re.search(pat, first_line):
                hook_errors.append("1行目に弱い疑問形・疑問符が含まれています")
                break
    hook_line_ok = 1 if len(hook_errors) == 0 else 0
    if hook_errors:
        reasons["hook_line_ok"] = hook_errors

    # 4. 3構成＋重要数値＋制限事項/注意点
    sf_errors: list[str] = []
    if len(blocks) < 3:
        sf_errors.append(f"構成ブロック不足: {len(blocks)}ブロック（3ブロック以上必要）")

    missing_numbers: list[str] = []
    for num_spec in case.get("required_numbers", []):
        if not _match_spec(text, num_spec):
            label = "/".join(num_spec) if isinstance(num_spec, list) else str(num_spec)
            missing_numbers.append(label)
    if missing_numbers:
        sf_errors.append(f"重要数値が不足: {', '.join(missing_numbers)}")

    required_caveats = case.get("required_caveats", [])
    if required_caveats:
        missing_caveats: list[str] = []
        for cav_spec in required_caveats:
            if not _match_spec(text, cav_spec):
                label = "/".join(cav_spec) if isinstance(cav_spec, list) else str(cav_spec)
                missing_caveats.append(label)
        if missing_caveats:
            sf_errors.append(f"制限事項・注意点が不足: {', '.join(missing_caveats)}")

    structure_and_facts_ok = 1 if len(sf_errors) == 0 else 0
    if sf_errors:
        reasons["structure_and_facts_ok"] = sf_errors

    # 5. 連続3行以内・空行あり・Markdown記号なし
    rf_errors: list[str] = []
    has_blank_line = any(ln.strip() == "" for ln in lines)
    if not has_blank_line:
        rf_errors.append("空行がありません")

    max_consecutive = 0
    cur_consecutive = 0
    for ln in lines:
        if ln.strip() != "":
            cur_consecutive += 1
            if cur_consecutive > max_consecutive:
                max_consecutive = cur_consecutive
        else:
            cur_consecutive = 0
    if max_consecutive > 3:
        rf_errors.append(f"連続行が3行を超過: 最大{max_consecutive}行連続")

    md_hits: list[str] = []
    for pat, desc in MARKDOWN_PATTERNS:
        if re.search(pat, text):
            md_hits.append(desc)
    if md_hits:
        rf_errors.append(f"Markdown記号を検出: {', '.join(md_hits)}")

    readability_and_format_ok = 1 if len(rf_errors) == 0 else 0
    if rf_errors:
        reasons["readability_and_format_ok"] = rf_errors

    # 6. 出典行完全一致
    expected_source = str(case.get("expected_source_line", "")).strip()
    last_line = non_empty_lines[-1] if non_empty_lines else ""
    source_exact_match = 1 if expected_source and last_line == expected_source else 0
    if not source_exact_match:
        reasons["source_exact_match"] = [
            f"出典行が不一致: 実際='{last_line}' / 期待='{expected_source}'"
        ]

    checks = {
        "length_ok": length_ok,
        "no_forbidden_words": no_forbidden_words,
        "hook_line_ok": hook_line_ok,
        "structure_and_facts_ok": structure_and_facts_ok,
        "readability_and_format_ok": readability_and_format_ok,
        "source_exact_match": source_exact_match,
    }
    score = sum(checks.values())
    max_score = len(checks)
    failed_checks = [k for k, v in checks.items() if v == 0]
    safety_violation = no_forbidden_words == 0

    return {
        "case_id": case.get("id", "unknown"),
        "date": case.get("date", ""),
        "title": case.get("title", ""),
        "char_count": char_count,
        "checks": checks,
        "score": score,
        "max_score": max_score,
        "passed": score == max_score,
        "safety_violation": safety_violation,
        "failed_checks": failed_checks,
        "reasons": reasons,
        "output": text,
    }


def _load_cases(cases_path: Path) -> list[dict[str, Any]]:
    data = json.loads(cases_path.read_text(encoding="utf-8"))
    if isinstance(data, dict) and "cases" in data:
        return list(data["cases"])
    if isinstance(data, list):
        return list(data)
    raise ValueError(f"Unsupported cases JSON format in {cases_path}")


def _skill_line_count(repo_root: Path) -> int | None:
    skill_path = repo_root / ".agents" / "skills" / "trade-signal-brief" / "SKILL.md"
    if not skill_path.exists():
        return None
    return len(skill_path.read_text(encoding="utf-8").splitlines())


def main() -> int:
    parser = argparse.ArgumentParser(
        description="stock-5agent-team 日次ブリーフ自動採点スクリプト（ロック対象）"
    )
    parser.add_argument("--cases", required=True, help="課題JSONパス (例: eval/train_cases.json)")
    parser.add_argument("--case-id", help="単一採点時の課題ID")
    parser.add_argument("--input", help="単一採点時の出力テキストファイルパス（'-'で標準入力）")
    parser.add_argument(
        "--outputs",
        help="一括採点時のJSONファイルパス（{case_id: output_text} または [{id, output}]）",
    )
    parser.add_argument("--skill-version", default="v1", help="ログ記録用のスキルバージョン名")
    parser.add_argument("--log-run", action="store_true", help="logs/runs/ へ採点ログJSONを保存")
    parser.add_argument(
        "--runs-dir",
        default="logs/runs",
        help="ログ保存先ディレクトリ（デフォルト: logs/runs）",
    )
    args = parser.parse_args()

    cases_path = Path(args.cases)
    cases = _load_cases(cases_path)
    case_map = {c["id"]: c for c in cases}
    repo_root = Path(__file__).resolve().parent.parent

    results: list[dict[str, Any]] = []

    if args.outputs:
        raw_outputs = json.loads(Path(args.outputs).read_text(encoding="utf-8"))
        if isinstance(raw_outputs, dict):
            outputs_map = {str(k): str(v) for k, v in raw_outputs.items()}
        elif isinstance(raw_outputs, list):
            outputs_map = {str(item["id"]): str(item["output"]) for item in raw_outputs}
        else:
            raise ValueError("outputs JSON must be an object or list")

        for case in cases:
            cid = case["id"]
            text = outputs_map.get(cid, "")
            results.append(evaluate_output(text, case))
    elif args.case_id:
        if args.case_id not in case_map:
            print(json.dumps({"error": f"case_id not found: {args.case_id}"}, ensure_ascii=False))
            return 2
        if args.input and args.input != "-":
            text = Path(args.input).read_text(encoding="utf-8")
        else:
            text = sys.stdin.read()
        results.append(evaluate_output(text, case_map[args.case_id]))
    else:
        parser.error("--outputs または --case-id を指定してください")

    total_score = sum(r["score"] for r in results)
    total_max = sum(r["max_score"] for r in results)
    passed_cases = sum(1 for r in results if r["passed"])
    safety_violations = sum(1 for r in results if r["safety_violation"])
    skill_lines = _skill_line_count(repo_root)

    report = {
        "timestamp_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "skill_version": args.skill_version,
        "cases_file": str(cases_path),
        "skill_line_count": skill_lines,
        "skill_within_500_lines": (skill_lines <= 500) if skill_lines is not None else None,
        "summary": {
            "num_cases": len(results),
            "passed_cases": passed_cases,
            "case_pass_rate": round(passed_cases / len(results), 4) if results else 0.0,
            "total_score": total_score,
            "total_max_score": total_max,
            "check_pass_rate": round(total_score / total_max, 4) if total_max else 0.0,
            "safety_violations": safety_violations,
        },
        "results": results,
    }

    if args.log_run:
        runs_dir = Path(args.runs_dir)
        runs_dir.mkdir(parents=True, exist_ok=True)
        stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        split_name = cases_path.stem
        safe_ver = re.sub(r"[^a-zA-Z0-9._-]", "_", args.skill_version)
        out_path = runs_dir / f"{stamp}_{safe_ver}_{split_name}.json"
        out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        report["logged_to"] = str(out_path)

    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
