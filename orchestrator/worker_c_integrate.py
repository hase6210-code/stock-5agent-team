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
    ResearchResult,
    TechnicalResult,
    VerificationReport,
)
from orchestrator.notifier import build_action_banner_html, build_action_banner_md


class IntegrateWorker:
    def merge(
        self,
        plan: ExecutionPlan,
        quant_results: List[TechnicalResult],
        research_results: List[ResearchResult],
    ) -> List[IntegratedSignal]:
        research_map = {r.symbol: r for r in research_results}
        rc = plan.risk_constraints
        max_risk_pct = float(rc.get("max_risk_per_trade_pct", 1.0))
        max_pos_pct = float(rc.get("max_position_pct", 20.0))
        strict_mode = bool(rc.get("strict_mode", False))

        signals: List[IntegratedSignal] = []
        for q in quant_results:
            r = research_map.get(q.symbol)
            sentiment = r.sentiment_label if r else "NEUTRAL"
            risk_flags = list(r.risk_flags) if r else []

            # Combine technical score + news sentiment
            combined_score = q.score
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

            # Risk-based position sizing: risk_pct / stop_distance_pct, capped at max_position_pct
            pos_size_pct = 0.0
            if (
                action == "BUY"
                and q.entry_price
                and q.stop_loss
                and q.entry_price > q.stop_loss
            ):
                stop_dist_pct = ((q.entry_price - q.stop_loss) / q.entry_price) * 100.0
                if stop_dist_pct > 0:
                    raw_pos = (max_risk_pct / stop_dist_pct) * 100.0
                    pos_size_pct = round(min(max_pos_pct, max(2.0, raw_pos)), 1)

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
                    technical_reasons=q.reasons,
                    news_sentiment=sentiment,
                    risk_flags=risk_flags,
                    backtest=asdict(q.backtest) if q.backtest else None,
                    top_headlines=[asdict(h) for h in (r.headlines[:3] if r else [])],
                    rsi14=q.rsi14,
                    trend=q.trend,
                    history=q.history,
                )
            )

        # Sort BUY first, then WATCH, then AVOID, descending by confidence_score
        order = {"BUY": 0, "WATCH": 1, "AVOID": 2}
        signals.sort(key=lambda s: (order.get(s.action, 9), -s.confidence_score))
        return signals

    @staticmethod
    def _weekdays_between(start_date_str: str, end_date_str: str) -> int:
        try:
            d0 = datetime.strptime(start_date_str[:10], "%Y-%m-%d").date()
            d1 = datetime.strptime(end_date_str[:10], "%Y-%m-%d").date()
            if d1 <= d0:
                return 0
            total_days = (d1 - d0).days
            full_weeks, rem = divmod(total_days, 7)
            weekdays = full_weeks * 5
            start_wd = d0.weekday()
            for offset in range(1, rem + 1):
                if (start_wd + offset) % 7 < 5:
                    weekdays += 1
            return weekdays
        except Exception:  # noqa: BLE001
            return 0

    def update_paper_portfolio(
        self,
        ledger_path: Path,
        signals: List[IntegratedSignal],
        initial_capital_jpy: float = 1000000.0,
        max_positions: int = 10,
        max_hold_days: int = 0,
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

        # 1. Check existing open positions for stop-loss / take-profit / time-stop hits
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
            elif (
                max_hold_days > 0
                and self._weekdays_between(pos.get("entry_date", ""), sig.as_of) >= max_hold_days
            ):
                exit_reason = "TIME_STOP"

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
                ledger["open_positions"][sig.symbol] = {
                    "symbol": sig.symbol,
                    "name": sig.name,
                    "market": sig.market,
                    "currency": sig.currency,
                    "entry_date": sig.as_of,
                    "entry_price": sig.entry_price,
                    "last_price": sig.close,
                    "stop_loss": sig.stop_loss,
                    "take_profit": sig.take_profit,
                    "position_size_pct": sig.position_size_pct,
                    "unrealized_pnl_pct": 0.0,
                }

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

    @staticmethod
    def _load_trade_brief_skill() -> str:
        """Load the evolving trade-signal-brief SKILL.md (stripped of YAML frontmatter)."""
        skill_path = (
            Path(__file__).resolve().parent.parent
            / ".agents"
            / "skills"
            / "trade-signal-brief"
            / "SKILL.md"
        )
        if not skill_path.exists():
            return ""
        raw = skill_path.read_text(encoding="utf-8").strip()
        if raw.startswith("---"):
            parts = raw.split("---", 2)
            if len(parts) == 3:
                raw = parts[2].strip()
        return raw

    @staticmethod
    def _fmt_ccy(val: Optional[float], currency: str) -> str:
        if val is None:
            return "-"
        if currency == "JPY":
            return f"¥{val:,.0f}"
        return f"${val:,.2f}"

    @staticmethod
    def _trend_label_ja(trend: str) -> str:
        mapping = {
            "UPTREND": "上昇トレンド",
            "SIDEWAYS": "レンジ横ばい",
            "DOWNTREND": "下降トレンド（警戒）",
        }
        return mapping.get(trend, trend)

    def _summarize_context(
        self,
        signals: List[IntegratedSignal],
        ledger: Optional[Dict[str, Any]],
        trade_actions: Optional[Dict[str, Any]],
    ) -> Dict[str, Any]:
        buys = [s for s in signals if s.action == "BUY"]
        watches = [s for s in signals if s.action == "WATCH"]
        avoids = [s for s in signals if s.action == "AVOID"]

        open_map = (ledger or {}).get("open_positions", {}) if ledger else {}
        held_syms = set(open_map.keys())
        if trade_actions is not None:
            new_buy_syms = {b["symbol"] for b in trade_actions.get("new_buys", [])}
            new_buy_signals = [s for s in buys if s.symbol in new_buy_syms]
            held_buy_signals = [s for s in buys if s.symbol not in new_buy_syms]
        elif ledger is not None:
            new_buy_signals = [s for s in buys if s.symbol not in held_syms]
            held_buy_signals = [s for s in buys if s.symbol in held_syms]
        else:
            new_buy_signals = list(buys)
            held_buy_signals = []

        spy = next((s for s in signals if s.symbol == "SPY"), None)

        # Top unheld clean WATCH candidates (up to 3)
        clean_watches = [
            s
            for s in watches
            if s.symbol != "SPY"
            and s.symbol not in held_syms
            and not s.risk_flags
            and s.news_sentiment != "CAUTIOUS"
        ][:3]

        skeptic_demoted = [
            f"{s.symbol} {s.name}"
            for s in watches + avoids
            if any("Skeptic" in flg for flg in s.risk_flags)
        ]
        cautious_flagged = [
            f"{s.symbol}"
            for s in watches + avoids
            if s.symbol != "SPY"
            and (
                any("Skeptic" not in flg for flg in s.risk_flags)
                or s.news_sentiment == "CAUTIOUS"
            )
        ]

        return {
            "buys": buys,
            "watches": watches,
            "avoids": avoids,
            "open_map": open_map,
            "held_syms": held_syms,
            "new_buy_signals": new_buy_signals,
            "held_buy_signals": held_buy_signals,
            "held_buy_set": {s.symbol for s in held_buy_signals},
            "spy": spy,
            "clean_watches": clean_watches,
            "skeptic_demoted": skeptic_demoted,
            "cautious_flagged": cautious_flagged,
        }

    def render_markdown_report(
        self,
        plan: ExecutionPlan,
        signals: List[IntegratedSignal],
        verification: VerificationReport,
        ledger: Optional[Dict[str, Any]] = None,
        trade_actions: Optional[Dict[str, Any]] = None,
    ) -> str:
        ctx = self._summarize_context(signals, ledger, trade_actions)
        buys = ctx["buys"]
        watches = ctx["watches"]
        avoids = ctx["avoids"]
        new_buy_signals: List[IntegratedSignal] = ctx["new_buy_signals"]
        held_buy_signals: List[IntegratedSignal] = ctx["held_buy_signals"]
        spy: Optional[IntegratedSignal] = ctx["spy"]

        # Optional Gemini executive commentary (if GEMINI_API_KEY is set), guided by evolving SKILL.md
        date_str = plan.created_at[:10] if plan.created_at else datetime.now(timezone.utc).strftime("%Y-%m-%d")
        summary_lines = [
            f"{s.symbol} ({s.name}): {s.action}, score={s.confidence_score}, close={s.close}, 1d={s.change_1d_pct:+.2f}%, rr={s.risk_reward}, news={s.news_sentiment}, flags={s.risk_flags}"
            for s in signals[:8]
        ]
        skill_rules = self._load_trade_brief_skill()
        base_prompt = (
            f"あなたは5エージェント株式分析チームのリスク管理アドバイザーです。\n"
            f"以下の手順書（SKILL.md）に厳密に従い、本日の分析結果から日本語ブリーフを作成してください。\n"
            f"出典行は必ず「出典：outputs/{date_str}/report.md」とすること。\n\n"
            f"{skill_rules}\n\n"
            f"--- 本日の分析データ ---\n"
            f"BUY={len(buys)}件 / WATCH={len(watches)}件 / AVOID={len(avoids)}件 / Verifier={verification.summary}\n"
            + "\n".join(summary_lines)
            if skill_rules
            else "あなたは株式リスク管理アドバイザーです。以下の5エージェント分析結果から、"
            "本日の相場状況と注目ポイントを日本語で3行以内で簡潔に要約してください（投資助言の断定は避けること）。\n"
            + "\n".join(summary_lines)
        )
        ai_comment = call_gemini(base_prompt)

        lines: List[str] = [
            f"# 5-Agent 株式デイリー要点レポート（{date_str}）",
            "",
        ]

        if trade_actions is not None:
            lines.extend(build_action_banner_md(trade_actions))

        # 1. Market & Audit 3-line summary
        lines.extend(["## 1. 相場と監査の要点", ""])
        if spy and spy.close > 0:
            lines.append(
                f"- **米国株ベンチマーク (SPY)**: {self._trend_label_ja(spy.trend)}（`{spy.trend}` / ${spy.close:,.2f} / 前日比 {spy.change_1d_pct:+.2f}%）"
            )
        held_buy_note = f"（ほか保有継続中のBUY {len(held_buy_signals)}件）" if held_buy_signals else ""
        lines.append(
            f"- **シグナル内訳（全{len(signals)}銘柄）**: 新規BUY **{len(new_buy_signals)}件**{held_buy_note} ／ 様子見(WATCH) {len(watches)}件 ／ 見送り(AVOID) {len(avoids)}件"
        )
        if verification.approved:
            lines.append(
                f"- **独立監査 (Verifier)**: ✅ **全{len(verification.checks)}項目クリア**（異常なし / Iteration {verification.iteration}）"
            )
        else:
            failed = [c for c in verification.checks if not c.passed]
            lines.append(
                f"- **独立監査 (Verifier)**: ⚠️ **要確認（{len(failed)}項目未達）**"
            )
            for c in failed:
                lines.append(f"  - ❌ {c.name}: {c.detail}")
        lines.append("")

        if ai_comment:
            lines.extend(["### AI ブリーフ要約", "", ai_comment, ""])

        # 2. Details ONLY for new actionable BUY candidates (eliminates duplicate noise for already-held positions)
        if new_buy_signals:
            lines.extend([f"## 2. 新規買い候補の根拠（{len(new_buy_signals)}件）", ""])
            for s in new_buy_signals:
                bt = s.backtest or {}
                bt_str = f"勝率 {bt.get('win_rate_pct', 0)}% / {bt.get('total_return_pct', 0):+.1f}%（{bt.get('trades', 0)}回）"
                reasons_short = "・".join(s.technical_reasons[:3]) if s.technical_reasons else "トレンド基準クリア"
                lines.append(
                    f"- **{s.symbol} {s.name}**（スコア {s.confidence_score} ｜ 1年BT: {bt_str}）\n"
                    f"  - 目安: 買値 {self._fmt_ccy(s.entry_price, s.currency)} ／ 損切り(SL) {self._fmt_ccy(s.stop_loss, s.currency)} "
                    f"／ 利確(TP) {self._fmt_ccy(s.take_profit, s.currency)}（R:R 1:{s.risk_reward}）\n"
                    f"  - 根拠: {reasons_short} ／ ニュース: `{s.news_sentiment}`"
                )
            lines.append("")

        # 3. Current Open Positions (sorted by unrealized P&L descending)
        if ledger:
            stats = ledger.get("stats", {})
            open_positions = list((ledger.get("open_positions") or {}).values())
            open_positions.sort(key=lambda p: float(p.get("unrealized_pnl_pct", 0.0)), reverse=True)
            sec_num = 3 if new_buy_signals else 2
            lines.extend([f"## {sec_num}. 保有中ポジション（{len(open_positions)}銘柄）", ""])
            lines.append(
                f"累計決済: {stats.get('closed_count', 0)}回（勝率 {stats.get('win_rate_pct', 0)}% / 平均損益 {stats.get('avg_closed_pnl_pct', 0):+.2f}%）"
            )
            lines.append("")
            if not open_positions:
                lines.append("- 現在保有中のポジションはありません。")
            else:
                for pos in open_positions:
                    sym = pos["symbol"]
                    cur = pos.get("currency", "USD")
                    pnl = float(pos.get("unrealized_pnl_pct", 0.0))
                    tag = " `[BUY継続]`" if sym in ctx["held_buy_set"] else ""
                    lines.append(
                        f"- **{sym} {pos['name']}**{tag}: **{pnl:+.2f}%** "
                        f"（買値 {self._fmt_ccy(pos['entry_price'], cur)} → 現在 {self._fmt_ccy(pos['last_price'], cur)} "
                        f"｜ SL {self._fmt_ccy(pos['stop_loss'], cur)} / TP {self._fmt_ccy(pos['take_profit'], cur)}）"
                    )
            lines.append("")

        # 4. Concise Watchlist & Caution Highlights (3 lines instead of 17-row table)
        last_sec = (4 if new_buy_signals else 3) if ledger else (3 if new_buy_signals else 2)
        lines.extend([f"## {last_sec}. 監視銘柄の注目・警戒メモ", ""])
        if ctx["clean_watches"]:
            w_items = " ／ ".join(
                f"**{s.symbol} {s.name}** ({s.confidence_score}点, {s.change_1d_pct:+.2f}%)"
                for s in ctx["clean_watches"]
            )
            lines.append(f"- **次の注目候補（上位WATCH）**: {w_items}")
        else:
            lines.append("- **次の注目候補（上位WATCH）**: 該当なし（警戒フラグなしの高スコア候補なし）")

        if ctx["skeptic_demoted"]:
            lines.append(f"- **Skeptic見送り（過去1年BT・地合い基準未達）**: {', '.join(ctx['skeptic_demoted'])}")
        if ctx["cautious_flagged"]:
            lines.append(f"- **ニュース警戒フラグ検出**: {', '.join(ctx['cautious_flagged'])}")
        lines.append("")
        lines.append(
            f"> ※ 全{len(signals)}銘柄のチャート・詳細スコアはダッシュボードで確認できます（Run ID: `{plan.run_id}`）。投資の最終判断はご自身で行ってください。"
        )
        return "\n".join(lines) + "\n"

    def render_html_report(
        self,
        plan: ExecutionPlan,
        signals: List[IntegratedSignal],
        verification: VerificationReport,
        ledger: Optional[Dict[str, Any]] = None,
        trade_actions: Optional[Dict[str, Any]] = None,
    ) -> str:
        """Renders a concise, mobile-first HTML email digest readable in 15-30 seconds."""
        import html as _html
        import os as _os

        ctx = self._summarize_context(signals, ledger, trade_actions)
        watches = ctx["watches"]
        avoids = ctx["avoids"]
        new_buy_signals: List[IntegratedSignal] = ctx["new_buy_signals"]
        held_buy_signals: List[IntegratedSignal] = ctx["held_buy_signals"]
        spy: Optional[IntegratedSignal] = ctx["spy"]

        date_str = plan.created_at[:10] if plan.created_at else datetime.now(timezone.utc).strftime("%Y-%m-%d")
        dashboard_url = _os.environ.get("DASHBOARD_URL", "").strip()
        near_map = {
            n["symbol"]: n["kind"]
            for n in ((trade_actions or {}).get("near_alerts") or [])
        }

        parts: List[str] = [
            "<!DOCTYPE html><html><body style='font-family:-apple-system,BlinkMacSystemFont,Segoe UI,Hiragino Sans,Meiryo,sans-serif;"
            "color:#0f172a;background:#ffffff;line-height:1.55;max-width:640px;margin:0 auto;padding:14px;'>",
            "<div style='display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;margin-bottom:6px;'>",
            f"<h2 style='margin:0;font-size:18px;color:#0f172a;'>📊 5-Agent 株式デイリー要点（{_html.escape(date_str)}）</h2>",
            "</div>",
            (
                f"<p style='margin:6px 0 12px 0;'><a href='{_html.escape(dashboard_url)}' "
                "style='display:inline-block;background:#4f46e5;color:#ffffff;text-decoration:none;"
                "padding:9px 14px;border-radius:8px;font-weight:700;font-size:13px;'>"
                "スマホでチャート＆全銘柄ダッシュボードを開く &rarr;</a></p>"
                if dashboard_url
                else ""
            ),
            build_action_banner_html(trade_actions) if trade_actions is not None else "",
        ]

        # Section 1: 3-Line Market & Audit Summary Box
        spy_html = ""
        if spy and spy.close > 0:
            spy_chg_col = "#15803d" if spy.change_1d_pct >= 0 else "#b91c1c"
            spy_html = (
                f"<div style='margin-bottom:4px;'>・<strong>相場地合い (SPY)</strong>："
                f"{_html.escape(self._trend_label_ja(spy.trend))} "
                f"（${spy.close:,.2f} / <span style='color:{spy_chg_col};font-weight:600;'>{spy.change_1d_pct:+.2f}%</span>）</div>"
            )

        held_note = f"（ほか保有継続BUY {len(held_buy_signals)}件）" if held_buy_signals else ""
        if verification.approved:
            audit_html = (
                f"<div style='margin-bottom:2px;'>・<strong>独立監査</strong>："
                f"<span style='color:#15803d;font-weight:700;'>✅ 全{len(verification.checks)}項目クリア</span>"
                f" <span style='color:#64748b;font-size:12px;'>(Iter {verification.iteration})</span></div>"
            )
        else:
            failed = [c for c in verification.checks if not c.passed]
            fail_items = "".join(
                f"<li>{_html.escape(c.name)}: {_html.escape(c.detail)}</li>" for c in failed
            )
            audit_html = (
                f"<div style='color:#cf222e;font-weight:700;'>・⚠️ 独立監査 要確認（{len(failed)}項目未達）"
                f"<ul style='margin:3px 0 0 18px;font-weight:400;font-size:12px;'>{fail_items}</ul></div>"
            )

        parts.append(
            "<div style='background:#f8fafc;border:1px solid #e2e8f0;border-radius:10px;padding:11px 14px;margin:12px 0;font-size:13px;'>"
            "<div style='font-weight:700;font-size:13.5px;color:#334155;margin-bottom:6px;'>📌 今日の相場と監査サマリー</div>"
            f"{spy_html}"
            f"<div style='margin-bottom:4px;'>・<strong>判定内訳（{len(signals)}銘柄）</strong>："
            f"新規BUY <strong>{len(new_buy_signals)}件</strong>{_html.escape(held_note)} ／ "
            f"様子見 {len(watches)}件 ／ 見送り {len(avoids)}件</div>"
            f"{audit_html}"
            "</div>"
        )

        # Section 2: New BUY Candidate Cards (only when there are new actionable buys!)
        if new_buy_signals:
            parts.append(
                f"<h3 style='margin:18px 0 8px 0;font-size:15px;color:#14532d;'>🟢 新規買い候補の根拠（{len(new_buy_signals)}件）</h3>"
            )
            for s in new_buy_signals:
                bt = s.backtest or {}
                bt_str = f"勝率 {bt.get('win_rate_pct', 0)}% / {bt.get('total_return_pct', 0):+.1f}%（{bt.get('trades', 0)}回）"
                reasons_short = "・".join(s.technical_reasons[:3]) if s.technical_reasons else "トレンド基準クリア"
                parts.append(
                    "<div style='border:1px solid #bbf7d0;background:#f0fdf4;border-radius:10px;padding:11px 13px;margin-bottom:10px;font-size:13px;'>"
                    f"<div style='display:flex;justify-content:space-between;align-items:baseline;gap:6px;flex-wrap:wrap;'>"
                    f"<div><strong style='font-size:14.5px;'>{_html.escape(s.symbol)} {_html.escape(s.name)}</strong> "
                    f"<span style='font-size:12px;color:#15803d;font-weight:700;'>スコア {s.confidence_score}</span></div>"
                    f"<div style='font-size:12px;color:#475569;'>1年BT: {_html.escape(bt_str)}</div>"
                    "</div>"
                    f"<div style='margin-top:5px;'>"
                    f"買値 <strong>{_html.escape(self._fmt_ccy(s.entry_price, s.currency))}</strong> ｜ "
                    f"損切り(SL) <span style='color:#cf222e;font-weight:600;'>{_html.escape(self._fmt_ccy(s.stop_loss, s.currency))}</span> ｜ "
                    f"利確(TP) <span style='color:#15803d;font-weight:600;'>{_html.escape(self._fmt_ccy(s.take_profit, s.currency))}</span> "
                    f"<span style='color:#64748b;font-size:12px;'>(R:R 1:{s.risk_reward})</span></div>"
                    f"<div style='margin-top:4px;font-size:12px;color:#334155;'>根拠: {_html.escape(reasons_short)}（ニュース: {_html.escape(s.news_sentiment)}）</div>"
                    "</div>"
                )

        # Section 3: Open Positions Table (4 compact columns — fits smartphone width without horizontal scroll)
        if ledger:
            stats = ledger.get("stats", {})
            open_positions = list((ledger.get("open_positions") or {}).values())
            open_positions.sort(key=lambda p: float(p.get("unrealized_pnl_pct", 0.0)), reverse=True)

            parts.append(
                "<h3 style='margin:18px 0 6px 0;font-size:15px;color:#0f172a;'>💼 現在保有中のポジション（仮想運用）</h3>"
                f"<div style='font-size:12px;color:#64748b;margin-bottom:8px;'>"
                f"保有中 <strong>{len(open_positions)}銘柄</strong> ｜ "
                f"累計決済 {stats.get('closed_count', 0)}回（勝率 {stats.get('win_rate_pct', 0)}% / 平均 {stats.get('avg_closed_pnl_pct', 0):+.2f}%）</div>"
            )
            if not open_positions:
                parts.append("<p style='font-size:13px;color:#64748b;'>現在保有中のポジションはありません。</p>")
            else:
                th = "border-bottom:2px solid #cbd5e1;padding:7px 6px;background:#f8fafc;text-align:left;font-size:12px;color:#475569;"
                td = "border-bottom:1px solid #e2e8f0;padding:8px 6px;font-size:12.5px;vertical-align:middle;"
                parts.append("<table style='border-collapse:collapse;width:100%;margin-bottom:14px;'>")
                parts.append(
                    f"<tr><th style='{th}'>銘柄</th><th style='{th}'>現在値<br><span style='font-weight:400;font-size:11px;'>(買値)</span></th>"
                    f"<th style='{th}'>含み損益</th><th style='{th}'>損切り(SL)<br>利確(TP)</th></tr>"
                )
                for pos in open_positions:
                    sym = pos["symbol"]
                    cur = pos.get("currency", "USD")
                    pnl = float(pos.get("unrealized_pnl_pct", 0.0))
                    pnl_col = "#15803d" if pnl >= 0 else "#cf222e"

                    badges: List[str] = []
                    if sym in ctx["held_buy_set"]:
                        badges.append(
                            "<span style='display:inline-block;background:#dcfce7;color:#166534;font-size:10.5px;"
                            "font-weight:700;padding:1px 5px;border-radius:4px;margin-top:2px;'>BUY継続</span>"
                        )
                    if near_map.get(sym) == "NEAR_TP":
                        badges.append(
                            "<span style='display:inline-block;background:#fef9c3;color:#854d0e;font-size:10.5px;"
                            "font-weight:700;padding:1px 5px;border-radius:4px;margin-top:2px;'>利確接近</span>"
                        )
                    elif near_map.get(sym) == "NEAR_SL":
                        badges.append(
                            "<span style='display:inline-block;background:#fee2e2;color:#991b1b;font-size:10.5px;"
                            "font-weight:700;padding:1px 5px;border-radius:4px;margin-top:2px;'>損切接近</span>"
                        )
                    badge_html = ("<br>" + " ".join(badges)) if badges else ""

                    parts.append(
                        "<tr>"
                        f"<td style='{td}'><strong>{_html.escape(sym)}</strong><br>"
                        f"<span style='font-size:11.5px;color:#475569;'>{_html.escape(pos['name'])}</span>{badge_html}</td>"
                        f"<td style='{td}'><strong>{_html.escape(self._fmt_ccy(pos['last_price'], cur))}</strong><br>"
                        f"<span style='font-size:11px;color:#64748b;'>({_html.escape(self._fmt_ccy(pos['entry_price'], cur))})</span></td>"
                        f"<td style='{td}color:{pnl_col};font-weight:800;font-size:13.5px;'>{pnl:+.2f}%</td>"
                        f"<td style='{td}font-size:11.5px;'>"
                        f"<span style='color:#cf222e;'>SL {_html.escape(self._fmt_ccy(pos['stop_loss'], cur))}</span><br>"
                        f"<span style='color:#15803d;'>TP {_html.escape(self._fmt_ccy(pos['take_profit'], cur))}</span></td>"
                        "</tr>"
                    )
                parts.append("</table>")

        # Section 4: Compact 3-Line Watchlist & Risk Highlights (replaces 17-row noise table)
        parts.append(
            "<div style='background:#f8fafc;border:1px solid #e2e8f0;border-radius:10px;padding:11px 14px;margin:14px 0;font-size:12.5px;color:#334155;'>"
            "<div style='font-weight:700;font-size:13px;margin-bottom:5px;'>👀 その他の監視銘柄メモ（要点）</div>"
        )
        if ctx["clean_watches"]:
            w_str = " ／ ".join(
                f"<strong>{_html.escape(s.symbol)} {_html.escape(s.name)}</strong> ({s.confidence_score}点)"
                for s in ctx["clean_watches"]
            )
            parts.append(f"<div style='margin-bottom:4px;'>・<strong>次の注目候補</strong>：{w_str}</div>")
        else:
            parts.append("<div style='margin-bottom:4px;'>・<strong>次の注目候補</strong>：該当なし</div>")

        if ctx["skeptic_demoted"]:
            parts.append(
                f"<div style='margin-bottom:4px;color:#64748b;'>・<strong>Skeptic見送り（過去BT未達）</strong>："
                f"{_html.escape(', '.join(ctx['skeptic_demoted']))}</div>"
            )
        if ctx["cautious_flagged"]:
            parts.append(
                f"<div style='color:#9a6700;'>・<strong>ニュース警戒検出</strong>："
                f"{_html.escape(', '.join(ctx['cautious_flagged']))}</div>"
            )
        parts.append("</div>")

        parts.append(
            "<p style='margin-top:16px;font-size:11.5px;color:#64748b;border-top:1px solid #e2e8f0;padding-top:10px;'>"
            f"Run ID: <code>{_html.escape(plan.run_id)}</code> ｜ "
            "全銘柄のチャート・詳細スコアはダッシュボードをご確認ください。投資の最終判断はご自身で行ってください。</p>"
            "</body></html>"
        )
        return "\n".join(parts)


