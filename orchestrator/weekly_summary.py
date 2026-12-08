"""Weekly Performance Summary & 1-Month Hybrid Phase 1 Graduation KPI Checker."""

import html as _html
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Tuple

PROJECT_ROOT = Path(__file__).resolve().parent.parent
TARGET_ACTIVE_DAYS = 15
BACKTEST_5Y_OOS_CALMAR = 1.1524  # Verified via autoresearch (5Y / 182 OOS trades)


def _load_all_runs() -> List[Dict[str, Any]]:
    log_path = PROJECT_ROOT / "logs" / "runs.jsonl"
    if not log_path.exists():
        return []
    runs: List[Dict[str, Any]] = []
    for line in log_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            runs.append(json.loads(line))
        except Exception:  # noqa: BLE001
            continue
    return runs


def build_weekly_summary() -> Tuple[str, str, Dict[str, Any]]:
    ledger_path = PROJECT_ROOT / "outputs" / "paper_portfolio.json"
    if ledger_path.exists():
        ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
    else:
        ledger = {"open_positions": {}, "closed_trades": [], "stats": {}}

    all_runs = _load_all_runs()
    cutoff = datetime.now(timezone.utc) - timedelta(days=7)
    runs_7d = []
    unique_days = set()
    approved_total = 0
    for r in all_runs:
        try:
            ts = datetime.fromisoformat(r["timestamp"])
            unique_days.add(ts.strftime("%Y-%m-%d"))
            if r.get("approved"):
                approved_total += 1
            if ts >= cutoff:
                runs_7d.append(r)
        except Exception:  # noqa: BLE001
            continue

    active_days = len(unique_days)
    approval_rate = round((approved_total / len(all_runs)) * 100.0, 1) if all_runs else 0.0

    stats = ledger.get("stats", {})
    closed = ledger.get("closed_trades", [])
    open_pos = ledger.get("open_positions", {})
    closed_count = len(closed)
    win_rate = float(stats.get("win_rate_pct", 0.0))
    avg_pnl = float(stats.get("avg_closed_pnl_pct", 0.0))

    # Combined portfolio P&L (open unrealized + closed trades)
    all_pnls = [float(p.get("unrealized_pnl_pct", 0.0)) for p in open_pos.values()] + [
        float(t.get("pnl_pct", 0.0)) for t in closed
    ]
    combined_avg_pnl = round(sum(all_pnls) / len(all_pnls), 2) if all_pnls else 0.0

    # 1-Month Hybrid Phase 1 graduation criteria
    ready_5y_bt = BACKTEST_5Y_OOS_CALMAR >= 1.0
    ready_days = active_days >= TARGET_ACTIVE_DAYS and approval_rate >= 90.0
    ready_forward = combined_avg_pnl > -8.0
    phase1_ready = ready_5y_bt and ready_days and ready_forward

    date_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    md_lines = [
        f"# 5-Agent 株式チーム 週次成績サマリー ({date_str})",
        "",
        "## 1. システム稼働状況",
        f"- 累計稼働日数: **{active_days} / {TARGET_ACTIVE_DAYS} 営業日**（直近7日: {len(runs_7d)}回 / 累計 Verifier 承認率: **{approval_rate}%**）",
        "",
        "## 2. ペーパートレード累計成績（最大10枠）",
        f"- 保有中ポジション: **{len(open_pos)}銘柄** / 決済済み: **{closed_count}回**",
        f"- 決済勝率: **{win_rate}%** / 決済平均損益: **{avg_pnl:+.2f}%** / 全体平均損益（含み込）: **{combined_avg_pnl:+.2f}%**",
        "",
        "## 3. Phase 1 卒業判定（1ヶ月ハイブリッド基準）",
        f"- [{'PASS' if ready_5y_bt else '進行中'}] 過去5年検証（未知1.5年 Calmar >= 1.0）: **{BACKTEST_5Y_OOS_CALMAR}** (`autoresearch` 検証済み)",
        f"- [{'PASS' if ready_days else '進行中'}] 稼働安定性（累計 {TARGET_ACTIVE_DAYS}営業日以上 ＆ 承認率 90%以上）: **{active_days}日 / {approval_rate}%**",
        f"- [{'PASS' if ready_forward else '警戒'}] 実相場フォワード（全体平均損益 > -8.0%）: **{combined_avg_pnl:+.2f}%**",
        f"- **総合判定**: {'Phase 2a（超少額実運用）へ移行可能！' if phase1_ready else f'Phase 1 検証を継続（残り {max(0, TARGET_ACTIVE_DAYS - active_days)} 営業日）'}",
        "",
        "## 4. 保有中ポジション一覧",
    ]
    if not open_pos:
        md_lines.append("- 現在保有中の仮想ポジションはありません。")
    else:
        for sym, pos in open_pos.items():
            md_lines.append(
                f"- `{sym}` ({pos['name']}): Entry {pos['entry_price']:,.2f} → 現在 {pos['last_price']:,.2f} "
                f"({pos['unrealized_pnl_pct']:+.2f}%) / SL {pos['stop_loss']:,.2f} / TP {pos['take_profit']:,.2f}"
            )

    md_text = "\n".join(md_lines) + "\n"

    th = "border:1px solid #d0d7de;padding:8px 10px;background:#f6f8fa;text-align:left;font-size:13px;"
    td = "border:1px solid #d0d7de;padding:8px 10px;font-size:13px;"
    pos_rows = ""
    for sym, pos in open_pos.items():
        pos_rows += (
            f"<tr><td style='{td}'><strong>{_html.escape(sym)}</strong> {_html.escape(pos['name'])}</td>"
            f"<td style='{td}'>{pos['entry_price']:,.2f}</td>"
            f"<td style='{td}'>{pos['last_price']:,.2f} ({pos['unrealized_pnl_pct']:+.2f}%)</td>"
            f"<td style='{td}'>{pos['stop_loss']:,.2f}</td>"
            f"<td style='{td}'>{pos['take_profit']:,.2f}</td></tr>"
        )
    if not pos_rows:
        pos_rows = f"<tr><td style='{td}' colspan='5'>現在保有中の仮想ポジションはありません。</td></tr>"

    html_text = (
        "<!DOCTYPE html><html><body style='font-family:-apple-system,BlinkMacSystemFont,Segoe UI,Helvetica,Arial,sans-serif;color:#24292f;line-height:1.6;max-width:820px;margin:0 auto;padding:16px;'>"
        f"<h2>5-Agent 株式チーム 週次成績サマリー ({_html.escape(date_str)})</h2>"
        f"<p>累計稼働: <strong>{active_days} / {TARGET_ACTIVE_DAYS} 営業日</strong>（Verifier承認率: <strong>{approval_rate}%</strong>）</p>"
        "<h3>ペーパートレード累計成績（最大10枠）</h3>"
        f"<p>保有中: <strong>{len(open_pos)}銘柄</strong> / 決済済: <strong>{closed_count}回</strong> / "
        f"全体平均損益（含み込）: <strong>{combined_avg_pnl:+.2f}%</strong></p>"
        "<h3>Phase 1 卒業判定（1ヶ月ハイブリッド基準）</h3><ul>"
        f"<li>[<strong>{'PASS' if ready_5y_bt else '進行中'}</strong>] 過去5年検証（未知1.5年 Calmar &ge; 1.0）: {BACKTEST_5Y_OOS_CALMAR}</li>"
        f"<li>[<strong>{'PASS' if ready_days else '進行中'}</strong>] 稼働安定性（{TARGET_ACTIVE_DAYS}営業日以上＆承認率90%以上）: {active_days}日 / {approval_rate}%</li>"
        f"<li>[<strong>{'PASS' if ready_forward else '警戒'}</strong>] 実相場フォワード（全体平均損益 &gt; -8.0%）: {combined_avg_pnl:+.2f}%</li>"
        f"</ul><p><strong>総合判定: {'Phase 2a（超少額実運用）へ移行可能！' if phase1_ready else f'Phase 1 検証を継続（残り {max(0, TARGET_ACTIVE_DAYS - active_days)} 営業日）'}</strong></p>"
        "<h3>保有中ポジション</h3>"
        "<table style='border-collapse:collapse;width:100%;'>"
        f"<tr><th style='{th}'>銘柄</th><th style='{th}'>Entry</th><th style='{th}'>現在値 (損益)</th><th style='{th}'>SL</th><th style='{th}'>TP</th></tr>"
        f"{pos_rows}</table>"
        "</body></html>"
    )

    out_dir = PROJECT_ROOT / "outputs"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "weekly_summary.md").write_text(md_text, encoding="utf-8")
    (out_dir / "weekly_summary.html").write_text(html_text, encoding="utf-8")

    meta = {
        "date": date_str,
        "active_days": active_days,
        "target_active_days": TARGET_ACTIVE_DAYS,
        "runs_7d": len(runs_7d),
        "approval_rate_pct": approval_rate,
        "open_count": len(open_pos),
        "closed_count": closed_count,
        "win_rate_pct": win_rate,
        "avg_closed_pnl_pct": avg_pnl,
        "combined_avg_pnl_pct": combined_avg_pnl,
        "phase1_ready": phase1_ready,
    }
    return md_text, html_text, meta
