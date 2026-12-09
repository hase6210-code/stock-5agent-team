"""Worker C (Integrate & Delivery): Merges quant + research, updates paper ledger, builds report."""

import json
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from orchestrator.llm_client import call_gemini
from orchestrator.models import (
    ExecutionPlan,
    IntegratedSignal,
    MacroSnapshot,
    ResearchResult,
    TechnicalResult,
    VerificationReport,
)


class IntegrateWorker:
    def merge(
        self,
        plan: ExecutionPlan,
        quant_results: List[TechnicalResult],
        research_results: List[ResearchResult],
        macro: Optional[MacroSnapshot] = None,
        open_positions: Optional[Dict[str, Any]] = None,
    ) -> List[IntegratedSignal]:
        research_map = {r.symbol: r for r in research_results}
        ticker_theme_map = {t.symbol: t.theme for t in plan.tickers}
        themes_cfg = (plan.outlook_2027 or {}).get("themes", {})

        rc = plan.risk_constraints
        max_risk_pct = float(rc.get("max_risk_per_trade_pct", 1.0))
        max_pos_pct = float(rc.get("max_position_pct", 20.0))
        strict_mode = bool(rc.get("strict_mode", False))
        macro_warn_min_score = int(rc.get("macro_warn_min_equity_score", 75))
        macro_warn_max_pos = float(rc.get("macro_warn_max_equity_pos_pct", 15.0))
        max_crowded_buys = int(rc.get("max_crowded_tech_buys", 3))
        macro_warning = bool(macro and (macro.warning_active or macro.danger_active))

        signals: List[IntegratedSignal] = []
        for q in quant_results:
            r = research_map.get(q.symbol)
            sentiment = r.sentiment_label if r else "NEUTRAL"
            risk_flags = list(r.risk_flags) if r else []
            reasons = list(q.reasons)

            theme_key = ticker_theme_map.get(q.symbol, "QUALITY_VALUE")
            theme_meta = themes_cfg.get(theme_key, {})
            theme_label = theme_meta.get("label", theme_key)
            theme_short = theme_meta.get("short_label", theme_label)
            score_bonus = int(theme_meta.get("score_bonus", 0))
            pos_size_mult = float(theme_meta.get("pos_size_mult", 1.0))
            defensive = bool(theme_meta.get("defensive", False))
            crowded_group = theme_meta.get("crowded_group")
            core_2027 = bool(theme_meta.get("core_2027", False))

            # Combine technical score + news sentiment + 2027 outlook theme bonus
            combined_score = q.score + score_bonus
            if score_bonus != 0:
                reasons.append(f"2027テーマ補正（{theme_short}: {score_bonus:+d}）")
            if sentiment == "BULLISH":
                combined_score += 8
            elif sentiment == "CAUTIOUS":
                combined_score -= 15
            if risk_flags:
                combined_score -= 10 * len(risk_flags)
            combined_score = max(0, min(100, combined_score))

            action = q.signal
            # Respect Skeptic/Planner rework exclusions (never override a Skeptic rejection)
            if action == "BUY" and q.symbol in plan.exclude_buy_symbols:
                action = "WATCH"
                if "Skeptic差し戻し（過去BTまたは地合い基準未達）" not in risk_flags:
                    risk_flags.append("Skeptic差し戻し（過去BTまたは地合い基準未達）")
            # Downgrade BUY if news has serious risk flags or CAUTIOUS sentiment
            if action == "BUY" and (sentiment == "CAUTIOUS" or risk_flags):
                action = "WATCH"
            if strict_mode and action == "BUY" and combined_score < 75:
                action = "WATCH"
            # 2027 Macro warning guard: non-defensive equities need score >= macro_warn_min_score
            if macro_warning and not defensive and action == "BUY" and combined_score < macro_warn_min_score:
                action = "WATCH"
                reasons.append(
                    f"2027マクロ警告点灯中のため非防衛株スコア基準({macro_warn_min_score}+)未達でWATCH降格"
                )

            # Risk-based position sizing: risk_pct / stop_distance_pct * theme_mult, capped at effective max
            pos_size_pct = 0.0
            if (
                action == "BUY"
                and q.entry_price
                and q.stop_loss
                and q.entry_price > q.stop_loss
            ):
                stop_dist_pct = ((q.entry_price - q.stop_loss) / q.entry_price) * 100.0
                if stop_dist_pct > 0:
                    raw_pos = (max_risk_pct / stop_dist_pct) * 100.0 * pos_size_mult
                    effective_max = (
                        min(max_pos_pct, macro_warn_max_pos)
                        if (macro_warning and not defensive)
                        else max_pos_pct
                    )
                    pos_size_pct = round(min(effective_max, max(2.0, raw_pos)), 1)

            signals.append(
                IntegratedSignal(
                    symbol=q.symbol,
                    name=q.name,
                    market=q.market,
                    currency=q.currency,
                    as_of=q.as_of,
                    action=action,
                    confidence_score=combined_score,
                    close=q.close,
                    change_1d_pct=q.change_1d_pct,
                    entry_price=q.entry_price,
                    stop_loss=q.stop_loss,
                    take_profit=q.take_profit,
                    risk_reward=q.risk_reward,
                    position_size_pct=pos_size_pct,
                    technical_reasons=reasons,
                    news_sentiment=sentiment,
                    risk_flags=risk_flags,
                    backtest=asdict(q.backtest) if q.backtest else None,
                    top_headlines=[asdict(h) for h in (r.headlines[:3] if r else [])],
                    rsi14=q.rsi14,
                    trend=q.trend,
                    history=q.history,
                    theme=theme_key,
                    theme_label=theme_label,
                    theme_short_label=theme_short,
                    defensive=defensive,
                    crowded_group=crowded_group,
                    core_2027=core_2027,
                )
            )

        # Sort BUY first, then WATCH, then AVOID, descending by confidence_score
        order = {"BUY": 0, "WATCH": 1, "AVOID": 2}
        signals.sort(key=lambda s: (order.get(s.action, 9), -s.confidence_score))

        # Enforce BIG_TECH_AI simultaneous BUY cap (keep highest-confidence candidates)
        crowded_buy_count = 0
        for s in signals:
            if s.action == "BUY" and s.crowded_group == "BIG_TECH_AI":
                if crowded_buy_count >= max_crowded_buys:
                    s.action = "WATCH"
                    s.position_size_pct = 0.0
                    s.technical_reasons.append(
                        f"BIG_TECH_AI同時BUY上限({max_crowded_buys}銘柄)超過のためWATCH降格"
                    )
                else:
                    crowded_buy_count += 1

        signals.sort(key=lambda s: (order.get(s.action, 9), -s.confidence_score))
        return signals

    def update_paper_portfolio(
        self,
        ledger_path: Path,
        signals: List[IntegratedSignal],
        initial_capital_jpy: float = 1000000.0,
        max_positions: int = 10,
        max_crowded_positions: int = 4,
    ) -> Dict[str, Any]:
        """Updates virtual paper-trading ledger (zero real money risk)."""
        if ledger_path.exists():
            ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
        else:
            ledger = {
                "initial_capital_jpy": initial_capital_jpy,
                "open_positions": {},
                "closed_trades": [],
                "updated_at": None,
            }

        signal_map = {s.symbol: s for s in signals}
        now_iso = datetime.now(timezone.utc).isoformat()

        # 1. Check existing open positions for stop-loss / take-profit hits
        to_close: List[str] = []
        for sym, pos in ledger["open_positions"].items():
            sig = signal_map.get(sym)
            if not sig or sig.close <= 0:
                continue
            pos["last_price"] = sig.close
            pos["unrealized_pnl_pct"] = round(
                ((sig.close - pos["entry_price"]) / pos["entry_price"]) * 100.0, 2
            )
            exit_reason = None
            if sig.close <= pos["stop_loss"]:
                exit_reason = "STOP_LOSS"
            elif sig.close >= pos["take_profit"]:
                exit_reason = "TAKE_PROFIT"

            if exit_reason:
                ledger["closed_trades"].append(
                    {
                        "symbol": sym,
                        "name": pos["name"],
                        "entry_date": pos["entry_date"],
                        "exit_date": sig.as_of,
                        "entry_price": pos["entry_price"],
                        "exit_price": sig.close,
                        "pnl_pct": pos["unrealized_pnl_pct"],
                        "reason": exit_reason,
                    }
                )
                to_close.append(sym)

        for sym in to_close:
            ledger["open_positions"].pop(sym, None)

        # Count current BIG_TECH_AI open positions (cap at max_crowded_positions)
        def _is_crowded(sym: str, pos_obj: Dict[str, Any]) -> bool:
            if pos_obj.get("crowded_group") == "BIG_TECH_AI":
                return True
            sig_obj = signal_map.get(sym)
            return bool(sig_obj and sig_obj.crowded_group == "BIG_TECH_AI")

        crowded_open_count = sum(
            1 for sym, pos in ledger["open_positions"].items() if _is_crowded(sym, pos)
        )

        # 2. Open new virtual positions for VERIFIED BUY signals (up to max_positions concurrent)
        for sig in signals:
            if (
                sig.action == "BUY"
                and sig.symbol not in ledger["open_positions"]
                and len(ledger["open_positions"]) < max_positions
                and sig.entry_price
                and sig.stop_loss
                and sig.take_profit
            ):
                if sig.crowded_group == "BIG_TECH_AI" and crowded_open_count >= max_crowded_positions:
                    continue
                ledger["open_positions"][sig.symbol] = {
                    "symbol": sig.symbol,
                    "name": sig.name,
                    "market": sig.market,
                    "currency": sig.currency,
                    "theme": sig.theme,
                    "crowded_group": sig.crowded_group,
                    "entry_date": sig.as_of,
                    "entry_price": sig.entry_price,
                    "last_price": sig.close,
                    "stop_loss": sig.stop_loss,
                    "take_profit": sig.take_profit,
                    "position_size_pct": sig.position_size_pct,
                    "unrealized_pnl_pct": 0.0,
                }
                if sig.crowded_group == "BIG_TECH_AI":
                    crowded_open_count += 1

        closed = ledger["closed_trades"]
        wins = sum(1 for t in closed if t["pnl_pct"] > 0)
        ledger["stats"] = {
            "open_count": len(ledger["open_positions"]),
            "closed_count": len(closed),
            "win_rate_pct": round((wins / len(closed)) * 100.0, 1) if closed else 0.0,
            "avg_closed_pnl_pct": (
                round(sum(t["pnl_pct"] for t in closed) / len(closed), 2) if closed else 0.0
            ),
        }
        ledger["updated_at"] = now_iso
        ledger_path.parent.mkdir(parents=True, exist_ok=True)
        ledger_path.write_text(json.dumps(ledger, ensure_ascii=False, indent=2), encoding="utf-8")
        return ledger

    def render_markdown_report(
        self,
        plan: ExecutionPlan,
        signals: List[IntegratedSignal],
        verification: VerificationReport,
        ledger: Optional[Dict[str, Any]] = None,
        macro: Optional[MacroSnapshot] = None,
    ) -> str:
        buys = [s for s in signals if s.action == "BUY"]
        watches = [s for s in signals if s.action == "WATCH"]
        avoids = [s for s in signals if s.action == "AVOID"]

        # Optional Gemini executive commentary (if GEMINI_API_KEY is set)
        ai_comment = None
        summary_lines = [
            f"{s.symbol} ({s.name}): {s.action}, score={s.confidence_score}, close={s.close}, 1d={s.change_1d_pct:+.2f}%, news={s.news_sentiment}"
            for s in signals[:8]
        ]
        ai_comment = call_gemini(
            "あなたは株式リスク管理アドバイザーです。以下の5エージェント分析結果から、"
            "本日の相場状況と注目ポイントを日本語で3行以内で簡潔に要約してください（投資助言の断定は避けること）。\n"
            + "\n".join(summary_lines)
        )

        status_badge = "APPROVED (検証済み)" if verification.approved else "NEEDS REVIEW (要確認)"
        lines: List[str] = [
            f"# 5-Agent 株式デイリーシグナルレポート",
            "",
            f"- **Run ID**: `{plan.run_id}` (Iteration: {verification.iteration})",
            f"- **生成日時 (UTC)**: {plan.created_at}",
            f"- **Verifier 判定**: **{status_badge}**",
            f"- **サマリー**: BUY候補 `{len(buys)}`件 / WATCH `{len(watches)}`件 / AVOID `{len(avoids)}`件",
            "",
        ]

        if macro:
            tnx_s = f"{macro.us10y_yield:.2f}% ({macro.us10y_status})" if macro.us10y_yield is not None else "N/A"
            wti_s = f"${macro.wti_oil:.2f} ({macro.wti_status})" if macro.wti_oil is not None else "N/A"
            capex_s = (
                f"{len(macro.capex_cut_symbols)}件 ({', '.join(macro.capex_cut_symbols)})"
                if macro.capex_cut_symbols
                else "0件 (OK)"
            )
            radar_state = "危険警戒 (DANGER)" if macro.danger_active else ("警戒点灯 (WARN)" if macro.warning_active else "正常圏 (ALL CLEAR)")
            lines.extend([
                "## 2027 機関投資家マクロ警告レーダー",
                "",
                f"- **総合ステータス**: **{radar_state}**",
                f"- **米10年債利回り (`^TNX`)**: {tnx_s} / **WTI原油 (`CL=F`)**: {wti_s} / **Big Tech CapEx削減警戒**: {capex_s}",
                "",
            ])

        if ai_comment:
            lines.extend(["## Gemini エグゼクティブ要約", "", ai_comment, ""])

        lines.extend(["## 1. BUY シグナル候補（検証済み）", ""])
        if not buys:
            lines.append("本日はすべてのリスク基準を満たす BUY シグナルはありませんでした（無理にエントリーしないのが安全です）。")
            lines.append("")
        else:
            lines.append("| 銘柄 | 市場 | 終値 (前日比) | Entry | 損切り (SL) | 利確目安 (TP) | R:R | 推奨枠 | 1年BT勝率 / 収益率 | スコア |")
            lines.append("| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |")
            for s in buys:
                bt = s.backtest or {}
                bt_str = f"{bt.get('win_rate_pct', 0)}% / {bt.get('total_return_pct', 0):+.1f}% ({bt.get('trades', 0)}回)"
                lines.append(
                    f"| **{s.symbol}** {s.name} | {s.market} | {s.close:,.2f} ({s.change_1d_pct:+.2f}%) "
                    f"| {s.entry_price:,.2f} | {s.stop_loss:,.2f} | {s.take_profit:,.2f} "
                    f"| 1:{s.risk_reward} | {s.position_size_pct}% | {bt_str} | {s.confidence_score} |"
                )
            lines.append("")
            for s in buys:
                lines.append(f"### {s.symbol}（{s.name}）の詳細根拠")
                if s.theme_label:
                    lines.append(f"- [2027テーマ] {s.theme_label}")
                for reason in s.technical_reasons:
                    lines.append(f"- [テクニカル] {reason}")
                lines.append(f"- [ニュース] センチメント: `{s.news_sentiment}`")
                for h in s.top_headlines[:2]:
                    lines.append(f"  - [{h['sentiment']}] {h['title']}")
                lines.append("")

        lines.extend(["## 2. WATCH / AVOID 一覧", ""])
        lines.append("| 銘柄 | 判定 | 終値 (前日比) | ニュース | 警戒フラグ | スコア |")
        lines.append("| :--- | :---: | :---: | :---: | :--- | :---: |")
        for s in watches + avoids:
            flags = ", ".join(s.risk_flags) if s.risk_flags else "-"
            lines.append(
                f"| {s.symbol} {s.name} | `{s.action}` | {s.close:,.2f} ({s.change_1d_pct:+.2f}%) "
                f"| {s.news_sentiment} | {flags} | {s.confidence_score} |"
            )
        lines.append("")

        lines.extend(["## 3. 独立 Verifier 監査結果", ""])
        for chk in verification.checks:
            mark = "PASS" if chk.passed else "FAIL"
            lines.append(f"- **[{mark}]** {chk.name}: {chk.detail}")
        lines.append("")

        if ledger:
            stats = ledger.get("stats", {})
            lines.extend(["## 4. ペーパートレード（仮想運用）状況", ""])
            lines.append(
                f"- 保有中: **{stats.get('open_count', 0)}銘柄** / 決済済: **{stats.get('closed_count', 0)}回** "
                f"/ 勝率: **{stats.get('win_rate_pct', 0)}%** / 平均損益: **{stats.get('avg_closed_pnl_pct', 0):+.2f}%**"
            )
            for sym, pos in ledger.get("open_positions", {}).items():
                lines.append(
                    f"  - `{sym}` ({pos['name']}): Entry {pos['entry_price']:,.2f} → 現在 {pos['last_price']:,.2f} "
                    f"({pos['unrealized_pnl_pct']:+.2f}%) / SL {pos['stop_loss']:,.2f} / TP {pos['take_profit']:,.2f}"
                )
            lines.append("")

        lines.append("> ※ 本レポートは情報整理およびペーパートレード検証用であり、投資の最終判断はご自身で行ってください。")
        return "\n".join(lines) + "\n"

    def render_html_report(
        self,
        plan: ExecutionPlan,
        signals: List[IntegratedSignal],
        verification: VerificationReport,
        ledger: Optional[Dict[str, Any]] = None,
        macro: Optional[MacroSnapshot] = None,
    ) -> str:
        """Renders an email-ready HTML report with inline CSS for crisp table rendering."""
        import html as _html
        import os as _os

        buys = [s for s in signals if s.action == "BUY"]
        watches = [s for s in signals if s.action == "WATCH"]
        avoids = [s for s in signals if s.action == "AVOID"]
        dashboard_url = _os.environ.get("DASHBOARD_URL", "").strip()

        th_style = (
            "border:1px solid #d0d7de;padding:8px 10px;background:#f6f8fa;"
            "text-align:left;font-size:13px;white-space:nowrap;"
        )
        td_style = (
            "border:1px solid #d0d7de;padding:8px 10px;font-size:13px;"
            "vertical-align:top;"
        )
        badge_color = "#1a7f37" if verification.approved else "#cf222e"
        status_text = "APPROVED (検証済み)" if verification.approved else "NEEDS REVIEW (要確認)"

        macro_banner = ""
        if macro:
            tnx_s = f"{macro.us10y_yield:.2f}% ({macro.us10y_status})" if macro.us10y_yield is not None else "N/A"
            wti_s = f"${macro.wti_oil:.2f} ({macro.wti_status})" if macro.wti_oil is not None else "N/A"
            capex_s = f"{len(macro.capex_cut_symbols)}件"
            bg = "#ffebe9" if macro.danger_active else ("#fff8c5" if macro.warning_active else "#dafbe1")
            border = "#cf222e" if macro.danger_active else ("#9a6700" if macro.warning_active else "#1a7f37")
            macro_banner = (
                f"<div style='border:1px solid {border};background:{bg};padding:10px 12px;border-radius:8px;margin-bottom:14px;font-size:13px;'>"
                f"<strong>2027 機関投資家マクロ警告レーダー:</strong> "
                f"米10年債 {_html.escape(tnx_s)} / WTI原油 {_html.escape(wti_s)} / Big Tech CapEx削減警戒 {_html.escape(capex_s)}"
                f"</div>"
            )

        parts: List[str] = [
            "<!DOCTYPE html><html><body style='font-family:-apple-system,BlinkMacSystemFont,Segoe UI,Helvetica,Arial,sans-serif;color:#24292f;line-height:1.6;max-width:860px;margin:0 auto;padding:16px;'>",
            "<h2 style='margin:0 0 8px 0;'>5-Agent 株式デイリーシグナルレポート</h2>",
            (
                f"<p style='margin:0 0 14px 0;'><a href='{_html.escape(dashboard_url)}' "
                "style='display:inline-block;background:#4f46e5;color:#ffffff;text-decoration:none;"
                "padding:9px 14px;border-radius:8px;font-weight:700;font-size:13px;'>"
                "スマホでチャート＆ダッシュボードを開く &rarr;</a></p>"
                if dashboard_url
                else ""
            ),
            f"<p style='margin:0 0 16px 0;font-size:13px;color:#57606a;'>"
            f"Run ID: <code>{_html.escape(plan.run_id)}</code> (Iteration {verification.iteration}) | "
            f"Verifier: <strong style='color:{badge_color};'>{status_text}</strong> | "
            f"BUY: <strong>{len(buys)}</strong> / WATCH: {len(watches)} / AVOID: {len(avoids)}</p>",
            macro_banner,
            "<h3 style='margin:20px 0 8px 0;'>1. BUY シグナル候補（検証済み）</h3>",
        ]

        if not buys:
            parts.append("<p>本日はすべてのリスク基準を満たす BUY シグナルはありませんでした。</p>")
        else:
            parts.append("<table style='border-collapse:collapse;width:100%;margin-bottom:16px;'>")
            parts.append(
                f"<tr><th style='{th_style}'>銘柄</th><th style='{th_style}'>市場</th>"
                f"<th style='{th_style}'>終値 (前日比)</th><th style='{th_style}'>Entry</th>"
                f"<th style='{th_style}'>損切り(SL)</th><th style='{th_style}'>利確(TP)</th>"
                f"<th style='{th_style}'>R:R</th><th style='{th_style}'>推奨枠</th>"
                f"<th style='{th_style}'>1年BT</th><th style='{th_style}'>スコア</th></tr>"
            )
            for s in buys:
                bt = s.backtest or {}
                bt_str = f"{bt.get('win_rate_pct', 0)}% / {bt.get('total_return_pct', 0):+.1f}% ({bt.get('trades', 0)}回)"
                parts.append(
                    f"<tr>"
                    f"<td style='{td_style}'><strong>{_html.escape(s.symbol)}</strong><br>{_html.escape(s.name)}</td>"
                    f"<td style='{td_style}'>{_html.escape(s.market)}</td>"
                    f"<td style='{td_style}'>{s.close:,.2f} ({s.change_1d_pct:+.2f}%)</td>"
                    f"<td style='{td_style}'>{s.entry_price:,.2f}</td>"
                    f"<td style='{td_style}'>{s.stop_loss:,.2f}</td>"
                    f"<td style='{td_style}'>{s.take_profit:,.2f}</td>"
                    f"<td style='{td_style}'>1:{s.risk_reward}</td>"
                    f"<td style='{td_style}'>{s.position_size_pct}%</td>"
                    f"<td style='{td_style}'>{_html.escape(bt_str)}</td>"
                    f"<td style='{td_style}'><strong>{s.confidence_score}</strong></td>"
                    f"</tr>"
                )
            parts.append("</table>")

        parts.append("<h3 style='margin:20px 0 8px 0;'>2. WATCH / AVOID 一覧</h3>")
        parts.append("<table style='border-collapse:collapse;width:100%;margin-bottom:16px;'>")
        parts.append(
            f"<tr><th style='{th_style}'>銘柄</th><th style='{th_style}'>判定</th>"
            f"<th style='{th_style}'>終値 (前日比)</th><th style='{th_style}'>ニュース</th>"
            f"<th style='{th_style}'>警戒フラグ</th><th style='{th_style}'>スコア</th></tr>"
        )
        for s in watches + avoids:
            flags = ", ".join(s.risk_flags) if s.risk_flags else "-"
            parts.append(
                f"<tr>"
                f"<td style='{td_style}'>{_html.escape(s.symbol)} {_html.escape(s.name)}</td>"
                f"<td style='{td_style}'><code>{_html.escape(s.action)}</code></td>"
                f"<td style='{td_style}'>{s.close:,.2f} ({s.change_1d_pct:+.2f}%)</td>"
                f"<td style='{td_style}'>{_html.escape(s.news_sentiment)}</td>"
                f"<td style='{td_style}'>{_html.escape(flags)}</td>"
                f"<td style='{td_style}'>{s.confidence_score}</td>"
                f"</tr>"
            )
        parts.append("</table>")

        parts.append("<h3 style='margin:20px 0 8px 0;'>3. 独立 Verifier 監査結果</h3><ul style='padding-left:20px;'>")
        for chk in verification.checks:
            color = "#1a7f37" if chk.passed else "#cf222e"
            mark = "PASS" if chk.passed else "FAIL"
            parts.append(
                f"<li><strong style='color:{color};'>[{mark}]</strong> "
                f"{_html.escape(chk.name)}: {_html.escape(chk.detail)}</li>"
            )
        parts.append("</ul>")

        if ledger:
            stats = ledger.get("stats", {})
            parts.append("<h3 style='margin:20px 0 8px 0;'>4. ペーパートレード（仮想運用）状況</h3>")
            parts.append(
                f"<p>保有中: <strong>{stats.get('open_count', 0)}銘柄</strong> / "
                f"決済済: <strong>{stats.get('closed_count', 0)}回</strong> / "
                f"勝率: <strong>{stats.get('win_rate_pct', 0)}%</strong></p>"
            )

        parts.append(
            "<p style='margin-top:20px;font-size:12px;color:#57606a;border-top:1px solid #d0d7de;padding-top:10px;'>"
            "※ 本レポートは情報整理およびペーパートレード検証用であり、投資の最終判断はご自身で行ってください。</p>"
            "</body></html>"
        )
        return "\n".join(parts)

