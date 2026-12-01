"""Independent Verifier Agent: Audits outputs against Planner criteria and decides accept/rework."""

from typing import List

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

        checks: List[VerificationCheck] = []
        rework: List[str] = []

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

        approved = all(c.passed for c in checks)
        summary = (
            f"全{len(checks)}項目の監査に合格（BUY候補 {len(buys)}件）"
            if approved
            else f"{sum(1 for c in checks if not c.passed)}項目が不合格。Plannerへ差し戻し。"
        )
        return VerificationReport(
            approved=approved,
            iteration=plan.iteration,
            checks=checks,
            rework_instructions=rework,
            summary=summary,
        )
