"""Weekly Performance Summary & 1-Month Hybrid Phase 1 Graduation KPI Checker."""

import html as _html
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Tuple

PROJECT_ROOT = Path(__file__).resolve().parent.parent
TARGET_ACTIVE_DAYS = 15
BACKTEST_5Y_OOS_CALMAR = 1.6425  # Verified via autoresearch PR #3/#5 (5Y / 142 OOS trades)


def _fmt_ccy(val: Any, currency: str = "USD") -> str:
    if val is None:
        return "-"
    num = float(val)
    if currency == "JPY":
        return f"¥{num:,.0f}"
    return f"${num:,.2f}"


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
    open_list = sorted(
        open_pos.values(),
        key=lambda p: float(p.get("unrealized_pnl_pct", 0.0)),
        reverse=True,
    )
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
    dashboard_url = os.environ.get("DASHBOARD_URL", "").strip()

    verdict_text = (
        "Phase 2a（超少額実運用）移行基準クリア"
        if phase1_ready
        else f"Phase 1 検証継続中（残り {max(0, TARGET_ACTIVE_DAYS - active_days)} 営業日）"
    )

    md_lines = [
        f"# 5-Agent 株式 週次要点サマリー（{date_str}）",
        "",
        "## 0. 今週の結論",
        f"- **総合ステータス**: **{verdict_text}**",
        f"- **稼働状況**: 累計 **{active_days}営業日**（直近7日: {len(runs_7d)}回実行 ／ 監査承認率 **{approval_rate}%**）",
        f"- **トータル平均損益（含み損益込）**: **{combined_avg_pnl:+.2f}%**（保有中 {len(open_list)}銘柄 ／ 決済済 {closed_count}回・勝率 {win_rate}%）",
        "",
        "## 1. 保有中ポジション（損益順）",
    ]
    if not open_list:
        md_lines.append("- 現在保有中の仮想ポジションはありません。")
    else:
        for pos in open_list:
            cur = pos.get("currency", "USD")
            pnl = float(pos.get("unrealized_pnl_pct", 0.0))
            md_lines.append(
                f"- **{pos['symbol']} {pos['name']}**: **{pnl:+.2f}%** "
                f"（買値 {_fmt_ccy(pos['entry_price'], cur)} → 現在 {_fmt_ccy(pos['last_price'], cur)} "
                f"｜ SL {_fmt_ccy(pos['stop_loss'], cur)} / TP {_fmt_ccy(pos['take_profit'], cur)}）"
            )

    if closed:
        md_lines.extend(["", "## 2. 直近の決済履歴（最新5件）"])
        for tr in reversed(closed[-5:]):
            md_lines.append(
                f"- **{tr['symbol']} {tr['name']}** ({tr.get('exit_date', '-')} / `{tr.get('reason', '-')}`): **{float(tr['pnl_pct']):+.2f}%**"
            )

    md_lines.extend(
        [
            "",
            "## 3. Phase 1 卒業チェック内訳",
            f"- [{'PASS' if ready_5y_bt else '進行中'}] 過去5年検証（未知1.5年 Calmar >= 1.0）: **{BACKTEST_5Y_OOS_CALMAR}**",
            f"- [{'PASS' if ready_days else '進行中'}] 稼働安定性（{TARGET_ACTIVE_DAYS}営業日以上 ＆ 承認率90%以上）: **{active_days}日 / {approval_rate}%**",
            f"- [{'PASS' if ready_forward else '警戒'}] 実相場フォワード（全体平均損益 > -8.0%）: **{combined_avg_pnl:+.2f}%**",
        ]
    )
    md_text = "\n".join(md_lines) + "\n"

    th = "border-bottom:2px solid #cbd5e1;padding:7px 6px;background:#f8fafc;text-align:left;font-size:12px;color:#475569;"
    td = "border-bottom:1px solid #e2e8f0;padding:8px 6px;font-size:12.5px;vertical-align:middle;"
    pos_rows = ""
    for pos in open_list:
        cur = pos.get("currency", "USD")
        pnl = float(pos.get("unrealized_pnl_pct", 0.0))
        pnl_col = "#15803d" if pnl >= 0 else "#cf222e"
        pos_rows += (
            f"<tr>"
            f"<td style='{td}'><strong>{_html.escape(pos['symbol'])}</strong><br>"
            f"<span style='font-size:11.5px;color:#475569;'>{_html.escape(pos['name'])}</span></td>"
            f"<td style='{td}'><strong>{_html.escape(_fmt_ccy(pos['last_price'], cur))}</strong><br>"
            f"<span style='font-size:11px;color:#64748b;'>({_html.escape(_fmt_ccy(pos['entry_price'], cur))})</span></td>"
            f"<td style='{td}color:{pnl_col};font-weight:800;font-size:13.5px;'>{pnl:+.2f}%</td>"
            f"<td style='{td}font-size:11.5px;'>"
            f"<span style='color:#cf222e;'>SL {_html.escape(_fmt_ccy(pos['stop_loss'], cur))}</span><br>"
            f"<span style='color:#15803d;'>TP {_html.escape(_fmt_ccy(pos['take_profit'], cur))}</span></td>"
            f"</tr>"
        )
    if not pos_rows:
        pos_rows = f"<tr><td style='{td}' colspan='4'>現在保有中の仮想ポジションはありません。</td></tr>"

    banner_border = "#15803d" if phase1_ready else "#475569"
    banner_bg = "#f0fdf4" if phase1_ready else "#f8fafc"
    comb_col = "#15803d" if combined_avg_pnl >= 0 else "#cf222e"
    dash_btn = (
        f"<p style='margin:6px 0 12px 0;'><a href='{_html.escape(dashboard_url)}' "
        "style='display:inline-block;background:#4f46e5;color:#ffffff;text-decoration:none;"
        "padding:9px 14px;border-radius:8px;font-weight:700;font-size:13px;'>"
        "スマホでチャート＆ダッシュボードを開く &rarr;</a></p>"
        if dashboard_url
        else ""
    )

    closed_html = ""
    if closed:
        c_items = "".join(
            f"<li><strong>{_html.escape(tr['symbol'])} {_html.escape(tr['name'])}</strong> "
            f"({_html.escape(str(tr.get('exit_date', '-')))} / {_html.escape(str(tr.get('reason', '-')))}): "
            f"<strong style='color:{'#15803d' if float(tr['pnl_pct']) >= 0 else '#cf222e'};'>{float(tr['pnl_pct']):+.2f}%</strong></li>"
            for tr in reversed(closed[-5:])
        )
        closed_html = (
            "<h3 style='margin:16px 0 6px 0;font-size:14.5px;'>📋 直近の決済履歴（最新5件）</h3>"
            f"<ul style='margin:4px 0 12px 18px;padding:0;font-size:12.5px;'>{c_items}</ul>"
        )

    html_text = (
        "<!DOCTYPE html><html><body style='font-family:-apple-system,BlinkMacSystemFont,Segoe UI,Hiragino Sans,Meiryo,sans-serif;"
        "color:#0f172a;background:#ffffff;line-height:1.55;max-width:640px;margin:0 auto;padding:14px;'>"
        f"<h2 style='margin:0 0 6px 0;font-size:18px;'>📈 5-Agent 週次要点サマリー（{_html.escape(date_str)}）</h2>"
        f"{dash_btn}"
        f"<div style='border:1.5px solid {banner_border};background:{banner_bg};border-radius:12px;padding:13px 15px;margin:12px 0;font-size:13px;'>"
        f"<div style='font-weight:800;font-size:15.5px;color:{banner_border};margin-bottom:6px;'>"
        f"{'✅ ' if phase1_ready else '⏳ '}{_html.escape(verdict_text)}</div>"
        f"<div>・<strong>全体平均損益（含み込）</strong>：<strong style='color:{comb_col};'>{combined_avg_pnl:+.2f}%</strong> "
        f"（保有 {len(open_list)}銘柄 ／ 決済 {closed_count}回・勝率 {win_rate}%）</div>"
        f"<div>・<strong>システム稼働</strong>：累計 <strong>{active_days}営業日</strong>（直近7日 {len(runs_7d)}回 ／ 承認率 {approval_rate}%）</div>"
        "</div>"
        "<h3 style='margin:16px 0 6px 0;font-size:15px;'>💼 保有中ポジション（損益順）</h3>"
        "<table style='border-collapse:collapse;width:100%;margin-bottom:14px;'>"
        f"<tr><th style='{th}'>銘柄</th><th style='{th}'>現在値<br><span style='font-weight:400;font-size:11px;'>(買値)</span></th>"
        f"<th style='{th}'>含み損益</th><th style='{th}'>損切り(SL)<br>利確(TP)</th></tr>"
        f"{pos_rows}</table>"
        f"{closed_html}"
        "<div style='background:#f8fafc;border:1px solid #e2e8f0;border-radius:10px;padding:10px 13px;font-size:12px;color:#475569;'>"
        "<strong>Phase 1 卒業基準チェック</strong>："
        f"5年BT未知Calmar {BACKTEST_5Y_OOS_CALMAR} [{'PASS' if ready_5y_bt else '進行中'}] ／ "
        f"稼働 {active_days}日・承認率{approval_rate}% [{'PASS' if ready_days else '進行中'}] ／ "
        f"全体損益 {combined_avg_pnl:+.2f}% [{'PASS' if ready_forward else '警戒'}]"
        "</div>"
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
