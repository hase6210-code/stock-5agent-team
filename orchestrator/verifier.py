"""Independent Skeptic / Verifier Agent: Evidence-based auditor that never mutates signals directly."""

from typing import List

from orchestrator.llm_client import call_gemini
from orchestrator.models import (
    ExecutionPlan,
    IntegratedSignal,
    TechnicalResult,
    VerificationCheck,
    VerificationReport,
)


class VerifierAgent:
    def verify(
        self,
        plan: ExecutionPlan,
        quant_results: List[TechnicalResult],
        signals: List[IntegratedSignal],
    ) -> VerificationReport:
        rc = plan.risk_constraints
        min_rr = float(rc.get("min_risk_reward_ratio", 1.5))
        max_rsi = float(rc.get("avoid_overbought_rsi", 72.0))
        max_pos_pct = float(rc.get("max_position_pct", 20.0))
        min_bt_ret = float(rc.get("min_backtest_return_pct", 0.0))
        min_bt_trades = int(rc.get("min_backtest_trades", 2))

        checks: List[VerificationCheck] = []
        rework: List[str] = []
        rejected_symbols: List[str] = []
        skeptic_notes: List[str] = []

        # 1. Data coverage check (>= 70%)
        total = max(len(quant_results), 1)
        valid = sum(1 for q in quant_results if q.error is None and q.close > 0)
        coverage = (valid / total) * 100.0
        cov_ok = coverage >= 70.0
        checks.append(
            VerificationCheck(
                name="市場データ取得率 (>= 70%)",
                passed=cov_ok,
                detail=f"{valid}/{total}銘柄 ({coverage:.1f}%)",
            )
        )
        if not cov_ok:
            rework.append("市場データの取得率が70%未満のため、再取得またはタイムアウト延長が必要")

        buys = [s for s in signals if s.action == "BUY"]
        quant_map = {q.symbol: q for q in quant_results}

        # 2. Price level integrity (Entry > SL and TP > Entry)
        bad_levels = [
            s.symbol
            for s in buys
            if not (s.entry_price and s.stop_loss and s.take_profit and s.stop_loss < s.entry_price < s.take_profit)
        ]
        lvl_ok = len(bad_levels) == 0
        checks.append(
            VerificationCheck(
                name="価格水準の整合性 (SL < Entry < TP)",
                passed=lvl_ok,
                detail="全BUY銘柄OK" if lvl_ok else f"不整合: {', '.join(bad_levels)}",
            )
        )
        if not lvl_ok:
            rework.append(f"価格水準が不整合な銘柄を除外: {', '.join(bad_levels)}")
            rejected_symbols.extend(bad_levels)

        # 3. Risk/Reward ratio check
        bad_rr = [s.symbol for s in buys if (s.risk_reward or 0) < min_rr]
        rr_ok = len(bad_rr) == 0
        checks.append(
            VerificationCheck(
                name=f"リスクリワード比 (>= {min_rr})",
                passed=rr_ok,
                detail="全BUY銘柄OK" if rr_ok else f"基準未満: {', '.join(bad_rr)}",
            )
        )
        if not rr_ok:
            rework.append(f"リスクリワード基準未満の銘柄を再調整: {', '.join(bad_rr)}")
            rejected_symbols.extend(bad_rr)

        # 4. Overbought RSI guard
        bad_rsi = [
            s.symbol for s in buys if quant_map.get(s.symbol) and quant_map[s.symbol].rsi14 >= max_rsi
        ]
        rsi_ok = len(bad_rsi) == 0
        checks.append(
            VerificationCheck(
                name=f"買われすぎガード (RSI < {max_rsi})",
                passed=rsi_ok,
                detail="全BUY銘柄OK" if rsi_ok else f"RSI過熱: {', '.join(bad_rsi)}",
            )
        )
        if not rsi_ok:
            rework.append(f"RSI過熱銘柄をBUYから除外: {', '.join(bad_rsi)}")
            rejected_symbols.extend(bad_rsi)

        # 5. Risk flag & position size guard
        bad_risk = [
            s.symbol
            for s in buys
            if s.risk_flags or s.news_sentiment == "CAUTIOUS" or s.position_size_pct > max_pos_pct
        ]
        risk_ok = len(bad_risk) == 0
        checks.append(
            VerificationCheck(
                name=f"ニュース警戒＆ポジション枠上限 (<= {max_pos_pct}%)",
                passed=risk_ok,
                detail="全BUY銘柄OK" if risk_ok else f"リスク超過: {', '.join(bad_risk)}",
            )
        )
        if not risk_ok:
            rework.append(f"ニュース警戒またはポジション上限超過を修正: {', '.join(bad_risk)}")
            rejected_symbols.extend(bad_risk)

        # 6. Backtest attached
        no_bt = [s.symbol for s in buys if not s.backtest]
        bt_ok = len(no_bt) == 0
        checks.append(
            VerificationCheck(
                name="1年バックテスト添付確認",
                passed=bt_ok,
                detail="全BUY銘柄に添付済み" if bt_ok else f"未添付: {', '.join(no_bt)}",
            )
        )
        if not bt_ok:
            rework.append(f"バックテスト未添付の銘柄を修正: {', '.join(no_bt)}")
            rejected_symbols.extend(no_bt)

        # 7. Skeptic Evidence Check: 1Y Backtest must show positive expectancy & sufficient trades
        weak_bt: List[str] = []
        weak_bt_details: List[str] = []
        for s in buys:
            bt = s.backtest or {}
            trades = int(bt.get("trades", 0))
            ret = float(bt.get("total_return_pct", 0.0))
            if trades < min_bt_trades or ret < min_bt_ret:
                weak_bt.append(s.symbol)
                weak_bt_details.append(f"{s.symbol}({ret:+.1f}%/{trades}回)")
        bt_ev_ok = len(weak_bt) == 0
        checks.append(
            VerificationCheck(
                name=f"Skeptic証拠チェック (1年BT >= {min_bt_ret:+.0f}% かつ {min_bt_trades}回以上)",
                passed=bt_ev_ok,
                detail="全BUY銘柄が過去1年プラス期待値" if bt_ev_ok else f"負の証拠により却下: {', '.join(weak_bt_details)}",
            )
        )
        if not bt_ev_ok:
            rework.append(f"1年BT期待値未達のBUY候補を却下してWATCHへ降格: {', '.join(weak_bt_details)}")
            rejected_symbols.extend(weak_bt)

        # 8. Macro Regime Check (SPY benchmark trend for US BUY candidates)
        spy_q = quant_map.get("SPY")
        macro_bad: List[str] = []
        if spy_q and spy_q.error is None and spy_q.trend == "DOWNTREND":
            for s in buys:
                if s.market == "US" and s.confidence_score < 85:
                    macro_bad.append(s.symbol)
            macro_detail = (
                "SPY下降トレンド中だが米国BUY候補は高スコア(85+)のみ"
                if not macro_bad
                else f"SPY下降トレンド中に低スコア米国BUYを検出: {', '.join(macro_bad)}"
            )
        elif spy_q and spy_q.error is None:
            macro_detail = f"SPY地合い={spy_q.trend} (終値 {spy_q.close:,.2f})"
        else:
            macro_detail = "ベンチマーク(SPY)未指定のため通常基準"

        macro_ok = len(macro_bad) == 0
        checks.append(
            VerificationCheck(
                name="マクロ地合いチェック (SPYトレンド整合性)",
                passed=macro_ok,
                detail=macro_detail,
            )
        )
        if not macro_ok:
            rework.append(f"SPY下降局面のため基準未満の米国株BUYを除外: {', '.join(macro_bad)}")
            rejected_symbols.extend(macro_bad)

        # Optional cross-model LLM Skeptic (runs ONLY on final BUY candidates to save quota/cost)
        approved = all(c.passed for c in checks)
        if approved and buys:
            buy_brief = "\n".join(
                f"- {s.symbol} ({s.name}): close={s.close}, RSI={s.rsi14}, score={s.confidence_score}, "
                f"1Y_BT={s.backtest}"
                for s in buys
            )
            ai_skeptic = call_gemini(
                "あなたは株式投資の独立した懐疑役（Skeptic）です。以下のBUY候補について、"
                "あえて『買うのを警戒すべきリスク要因』だけを各銘柄1行・日本語で簡潔に指摘してください。\n"
                + buy_brief,
                role="skeptic",
            )
            if ai_skeptic:
                skeptic_notes.append(ai_skeptic)

        unique_rejected = list(dict.fromkeys(rejected_symbols))
        summary = (
            f"全{len(checks)}項目のSkeptic監査に合格（BUY候補 {len(buys)}件）"
            if approved
            else f"{sum(1 for c in checks if not c.passed)}項目が不合格。証拠付きでPlannerへ差し戻し。"
        )
        return VerificationReport(
            approved=approved,
            iteration=plan.iteration,
            checks=checks,
            rework_instructions=rework,
            rejected_symbols=unique_rejected,
            skeptic_notes=skeptic_notes,
            summary=summary,
        )
