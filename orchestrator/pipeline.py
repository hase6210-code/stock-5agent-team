"""Antigravity 5-Agent Orchestrator: Planner -> Parallel Workers (A, B, C) -> Verifier (with Iterate loop)."""

import argparse
import json
import os
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from orchestrator.dashboard import build_dashboard_html
from orchestrator.mailer import send_email_smtp
from orchestrator.notifier import (
    build_email_subject,
    build_line_message,
    compute_trade_actions,
    send_line_push,
)
from orchestrator.planner import PlannerAgent
from orchestrator.verifier import VerifierAgent
from orchestrator.weekly_summary import build_weekly_summary
from orchestrator.worker_a_quant import QuantWorker
from orchestrator.worker_b_research import ResearchWorker
from orchestrator.worker_c_integrate import IntegrateWorker

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def run_5agent_pipeline(
    markets: Optional[List[str]] = None,
    dry_run_ledger: bool = False,
    send_email: bool = False,
    send_line: bool = False,
) -> Dict[str, Any]:
    t0 = time.monotonic()
    run_id = f"run-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"

    brief = json.loads((PROJECT_ROOT / "config" / "brief.json").read_text(encoding="utf-8"))
    watchlist = json.loads((PROJECT_ROOT / "config" / "watchlist.json").read_text(encoding="utf-8"))

    max_iterations = int(brief.get("orchestration", {}).get("max_iterations", 2))
    timeout = int(brief.get("orchestration", {}).get("timeout_seconds", 20))

    planner = PlannerAgent()
    worker_a = QuantWorker()
    worker_b = ResearchWorker()
    worker_c = IntegrateWorker()
    verifier = VerifierAgent()

    rework_instructions: Optional[List[str]] = None
    rejected_symbols: List[str] = []
    plan = None
    quant_results = []
    research_results = []
    signals = []
    verification = None
    timings: Dict[str, float] = {}

    for iteration in range(1, max_iterations + 1):
        # 1. Planner (Brain) — emits structured 4-line briefs & handles Skeptic rejections
        tp = time.monotonic()
        plan = planner.create_plan(
            run_id=run_id,
            brief=brief,
            watchlist=watchlist,
            iteration=iteration,
            rework_instructions=rework_instructions,
            rejected_symbols=rejected_symbols,
            markets_filter=markets,
        )
        timings[f"planner_iter{iteration}_sec"] = round(time.monotonic() - tp, 2)

        # 2. Worker Pool (Worker A & Worker B run in parallel with clean isolated contexts)
        # Cost-aware replanning: reuse fetched data on rework if coverage was already >= 70%
        need_fetch = iteration == 1 or (
            len(quant_results) == 0
            or (sum(1 for q in quant_results if q.error is None and q.close > 0) / max(len(quant_results), 1)) < 0.7
        )
        tw = time.monotonic()
        if need_fetch:
            with ThreadPoolExecutor(max_workers=2) as pool:
                fut_a = pool.submit(worker_a.run, plan.tickers, plan.risk_constraints, timeout)
                fut_b = pool.submit(worker_b.run, plan.tickers, timeout)
                quant_results = fut_a.result()
                research_results = fut_b.result()
        timings[f"workers_ab_parallel_iter{iteration}_sec"] = round(time.monotonic() - tw, 2)

        # 3. Worker C (Integrate)
        tc = time.monotonic()
        signals = worker_c.merge(plan, quant_results, research_results)
        timings[f"worker_c_merge_iter{iteration}_sec"] = round(time.monotonic() - tc, 2)

        # 4. Independent Skeptic / Verifier (never mutates signals; returns rework to Planner)
        tv = time.monotonic()
        verification = verifier.verify(plan, quant_results, signals)
        timings[f"verifier_iter{iteration}_sec"] = round(time.monotonic() - tv, 2)

        if verification.approved:
            break
        rework_instructions = verification.rework_instructions
        rejected_symbols = list(dict.fromkeys(rejected_symbols + verification.rejected_symbols))

    assert plan is not None and verification is not None

    # 5. Update Paper Trading Ledger (only when approved and enabled)
    ledger = None
    ledger_path = PROJECT_ROOT / "outputs" / "paper_portfolio.json"
    prev_ledger = (
        json.loads(ledger_path.read_text(encoding="utf-8"))
        if ledger_path.exists()
        else None
    )
    initial_capital_jpy = float(
        brief.get("risk_constraints", {}).get("initial_capital_jpy", 1000000)
    )
    max_hold_days = int(plan.risk_constraints.get("max_hold_days", 0))
    if (
        verification.approved
        and brief.get("delivery", {}).get("paper_trading_enabled", True)
        and not dry_run_ledger
    ):
        ledger = worker_c.update_paper_portfolio(
            ledger_path=ledger_path,
            signals=signals,
            initial_capital_jpy=initial_capital_jpy,
            max_positions=int(brief.get("delivery", {}).get("max_paper_positions", 10)),
            max_hold_days=max_hold_days,
        )

    trade_actions = compute_trade_actions(
        prev_ledger=prev_ledger,
        new_ledger=ledger,
        signals=signals,
        approved=verification.approved,
        initial_capital_jpy=initial_capital_jpy,
        max_hold_days=max_hold_days,
    )

    # 6. Write Verified Deliverables (L4 Outputs)
    date_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    out_dir = PROJECT_ROOT / "outputs" / date_str
    out_dir.mkdir(parents=True, exist_ok=True)

    report_md = worker_c.render_markdown_report(
        plan, signals, verification, ledger, trade_actions=trade_actions
    )
    report_path = out_dir / "report.md"
    report_path.write_text(report_md, encoding="utf-8")

    report_html = worker_c.render_html_report(
        plan, signals, verification, ledger, trade_actions=trade_actions
    )
    report_html_path = out_dir / "report.html"
    report_html_path.write_text(report_html, encoding="utf-8")

    actions_path = out_dir / "actions.json"
    actions_path.write_text(
        json.dumps(trade_actions, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    # Count unique active trading days from runs.jsonl for Phase 1 1-month progress
    log_file = PROJECT_ROOT / "logs" / "runs.jsonl"
    active_dates = {date_str}
    if log_file.exists():
        for ln in log_file.read_text(encoding="utf-8").splitlines():
            try:
                active_dates.add(json.loads(ln)["timestamp"][:10])
            except Exception:  # noqa: BLE001
                continue

    # Build interactive self-contained HTML dashboard (outputs/dashboard.html + docs/index.html for mobile web)
    dashboard_path = build_dashboard_html(
        plan=plan,
        signals=signals,
        verification=verification,
        ledger=ledger,
        output_path=PROJECT_ROOT / "outputs" / "dashboard.html",
        active_days=len(active_dates),
    )
    docs_index = PROJECT_ROOT / "docs" / "index.html"
    docs_index.parent.mkdir(parents=True, exist_ok=True)
    docs_index.write_text(dashboard_path.read_text(encoding="utf-8"), encoding="utf-8")
    (PROJECT_ROOT / "docs" / ".nojekyll").write_text("", encoding="utf-8")

    signals_path = out_dir / "signals.json"
    signals_path.write_text(
        json.dumps([s.to_dict() for s in signals], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    verification_path = out_dir / "verification.json"
    verification_path.write_text(
        json.dumps(verification.to_dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    plan_path = out_dir / "plan.json"
    plan_path.write_text(
        json.dumps(plan.to_dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    # 7. Optional SMTP Email & LINE Messaging API Delivery
    email_sent = False
    recipient = (
        os.environ.get("EMAIL_RECIPIENT", "").strip()
        or brief.get("delivery", {}).get("email_recipient", "").strip()
    )
    if send_email and recipient:
        subject = build_email_subject(date_str, trade_actions, verification.approved)
        email_sent = send_email_smtp(
            recipient=recipient,
            subject=subject,
            html_body=report_html,
            text_body=report_md,
        )

    line_sent = False
    if send_line:
        dashboard_url = os.environ.get("DASHBOARD_URL", "").strip()
        line_text = build_line_message(
            date_str=date_str,
            actions=trade_actions,
            verification=verification,
            signals=signals,
            dashboard_url=dashboard_url,
        )
        line_sent = send_line_push(line_text)

    # 8. Observability & Audit Log (JSONL — mirrors GCP Cloud Logging / BigQuery schema)
    total_sec = round(time.monotonic() - t0, 2)
    log_entry = {
        "run_id": run_id,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "approved": verification.approved,
        "iterations": verification.iteration,
        "tickers_count": len(plan.tickers),
        "buy_count": sum(1 for s in signals if s.action == "BUY"),
        "watch_count": sum(1 for s in signals if s.action == "WATCH"),
        "avoid_count": sum(1 for s in signals if s.action == "AVOID"),
        "has_trade_action": trade_actions["has_action"],
        "new_buy_count": len(trade_actions["new_buys"]),
        "exit_count": len(trade_actions["exits"]),
        "total_latency_sec": total_sec,
        "timings": timings,
        "email_sent": email_sent,
        "line_sent": line_sent,
        "report_path": str(report_path.relative_to(PROJECT_ROOT)),
        "report_html_path": str(report_html_path.relative_to(PROJECT_ROOT)),
        "dashboard_path": str(dashboard_path.relative_to(PROJECT_ROOT)),
    }
    log_dir = PROJECT_ROOT / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    with (log_dir / "runs.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(log_entry, ensure_ascii=False) + "\n")

    return log_entry


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the 5-Agent Stock Analysis & Signal Team.")
    parser.add_argument(
        "--markets",
        nargs="+",
        choices=["JP", "US"],
        help="Optional market filter (e.g. --markets US or --markets JP US)",
    )
    parser.add_argument(
        "--dry-run-ledger",
        action="store_true",
        help="Do not mutate outputs/paper_portfolio.json",
    )
    parser.add_argument(
        "--send-email",
        action="store_true",
        help="Send the report via SMTP (requires SMTP_USER and SMTP_PASS env vars)",
    )
    parser.add_argument(
        "--send-line",
        action="store_true",
        help="Send actionable push notification via LINE Messaging API (requires LINE_CHANNEL_ACCESS_TOKEN and LINE_USER_ID)",
    )
    parser.add_argument(
        "--weekly-summary",
        action="store_true",
        help="Generate weekly performance summary instead of daily scan",
    )
    args = parser.parse_args()

    if args.weekly_summary:
        brief = json.loads((PROJECT_ROOT / "config" / "brief.json").read_text(encoding="utf-8"))
        recipient = (
            os.environ.get("EMAIL_RECIPIENT", "").strip()
            or brief.get("delivery", {}).get("email_recipient", "").strip()
        )
        md_text, html_text, meta = build_weekly_summary()
        if args.send_email and recipient:
            meta["email_sent"] = send_email_smtp(
                recipient=recipient,
                subject=f"[5-Agent 株式週次サマリー] {meta['date']} 勝率{meta['win_rate_pct']}% ({meta['closed_count']}回)",
                html_body=html_text,
                text_body=md_text,
            )
        print(json.dumps(meta, ensure_ascii=False, indent=2))
        return

    summary = run_5agent_pipeline(
        markets=args.markets,
        dry_run_ledger=args.dry_run_ledger,
        send_email=args.send_email,
        send_line=args.send_line,
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
