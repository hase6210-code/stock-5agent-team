"""Planner Agent: Decomposes brief, sets risk rules, assigns workers, and replans on rework."""

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from orchestrator.models import ExecutionPlan, TickerInfo


class PlannerAgent:
    def create_plan(
        self,
        run_id: str,
        brief: Dict[str, Any],
        watchlist: Dict[str, Any],
        iteration: int = 1,
        rework_instructions: Optional[List[str]] = None,
        markets_filter: Optional[List[str]] = None,
    ) -> ExecutionPlan:
        tickers: List[TickerInfo] = []
        markets_dict = watchlist.get("markets", {})
        for market_code, entries in markets_dict.items():
            if markets_filter and market_code not in markets_filter:
                continue
            for item in entries:
                tickers.append(
                    TickerInfo(
                        symbol=item["symbol"],
                        name=item["name"],
                        market=market_code,
                        currency=item.get("currency", "USD"),
                    )
                )

        risk_constraints = dict(brief.get("risk_constraints", {}))
        replan_notes = None

        # Cost-aware & safety-aware replanning if Verifier requested rework
        if iteration > 1 and rework_instructions:
            replan_notes = " / ".join(rework_instructions)
            # Tighten filters on retry to ensure strict compliance
            risk_constraints["strict_mode"] = True
            risk_constraints["min_risk_reward_ratio"] = max(
                float(risk_constraints.get("min_risk_reward_ratio", 1.5)), 1.6
            )

        assignments = {
            "worker_a_quant": (
                f"Fetch 1Y daily OHLCV for {len(tickers)} tickers, compute SMA/RSI/MACD/ATR, "
                "run 1Y swing backtest, and calculate entry/stop-loss/take-profit."
            ),
            "worker_b_research": (
                f"Fetch latest headlines for {len(tickers)} tickers, score sentiment, "
                "and detect risk flags (earnings shock, downgrades, legal/regulatory risks)."
            ),
            "worker_c_integrate": (
                "Merge quant + research outputs, apply risk-based position sizing, "
                "update paper-trading ledger, and generate verified Markdown & Gmail report."
            ),
        }

        return ExecutionPlan(
            run_id=run_id,
            iteration=iteration,
            created_at=datetime.now(timezone.utc).isoformat(),
            tickers=tickers,
            risk_constraints=risk_constraints,
            verification_criteria=list(brief.get("acceptance_criteria", [])),
            worker_assignments=assignments,
            replan_notes=replan_notes,
        )
