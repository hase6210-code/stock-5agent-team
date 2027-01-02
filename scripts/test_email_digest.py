#!/usr/bin/env python3
"""Unit tests for the concise, smartphone-first daily & weekly email digest."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from orchestrator.models import (
    ExecutionPlan,
    IntegratedSignal,
    TickerInfo,
    VerificationCheck,
    VerificationReport,
)
from orchestrator.notifier import build_email_subject, compute_trade_actions
from orchestrator.worker_c_integrate import IntegrateWorker


def _make_plan() -> ExecutionPlan:
    return ExecutionPlan(
        run_id="run-test-digest",
        iteration=1,
        created_at="2027-01-01T03:47:00+00:00",
        tickers=[TickerInfo("7203.T", "トヨタ自動車", "JP", "JPY")],
        risk_constraints={},
        verification_criteria=[],
        worker_assignments={},
    )


def _make_signal(
    symbol: str,
    name: str,
    market: str,
    currency: str,
    action: str,
    close: float,
    score: int = 90,
    risk_flags: list[str] | None = None,
) -> IntegratedSignal:
    return IntegratedSignal(
        symbol=symbol,
        name=name,
        market=market,
        currency=currency,
        as_of="2027-01-01",
        action=action,
        confidence_score=score,
        close=close,
        change_1d_pct=1.2,
        entry_price=close if action == "BUY" else None,
        stop_loss=round(close * 0.94, 2) if action == "BUY" else None,
        take_profit=round(close * 1.15, 2) if action == "BUY" else None,
        risk_reward=2.8 if action == "BUY" else None,
        position_size_pct=15.0 if action == "BUY" else 0.0,
        technical_reasons=["上昇トレンド（終値 > SMA20 > SMA50）", "長期線（SMA200）を上回る"],
        news_sentiment="NEUTRAL",
        risk_flags=risk_flags or [],
        backtest={"trades": 5, "win_rate_pct": 60.0, "total_return_pct": 14.2, "max_drawdown_pct": 8.1},
        top_headlines=[],
        rsi14=55.0,
        trend="SIDEWAYS" if symbol == "SPY" else "UPTREND",
    )


class ConciseEmailDigestTests(unittest.TestCase):
    def test_no_action_day_hides_held_buy_duplicate_table_and_shows_open_positions(self) -> None:
        plan = _make_plan()
        signals = [
            _make_signal("7203.T", "トヨタ自動車", "JP", "JPY", "BUY", 3627.0, 90),
            _make_signal("6758.T", "ソニーグループ", "JP", "JPY", "WATCH", 4284.0, 80),
            _make_signal("AMZN", "Amazon", "US", "USD", "WATCH", 270.0, 100, ["Skeptic差し戻し（過去BTまたは地合い基準未達）"]),
            _make_signal("SPY", "S&P 500 ETF", "US", "USD", "WATCH", 723.41, 50),
        ]
        ledger = {
            "initial_capital_jpy": 1000000.0,
            "open_positions": {
                "7203.T": {
                    "symbol": "7203.T",
                    "name": "トヨタ自動車",
                    "market": "JP",
                    "currency": "JPY",
                    "entry_date": "2026-12-01",
                    "entry_price": 3384.0,
                    "last_price": 3627.0,
                    "stop_loss": 3210.6,
                    "take_profit": 3687.44,
                    "position_size_pct": 18.5,
                    "unrealized_pnl_pct": 7.18,
                }
            },
            "closed_trades": [],
            "stats": {"open_count": 1, "closed_count": 0, "win_rate_pct": 0.0, "avg_closed_pnl_pct": 0.0},
        }
        verification = VerificationReport(
            approved=True,
            iteration=1,
            checks=[
                VerificationCheck("市場データ取得率 (>= 70%)", True, "4/4 (100%)"),
                VerificationCheck("リスクリワード比 (>= 1.6)", True, "OK"),
            ],
            summary="OK",
        )
        actions = compute_trade_actions(
            prev_ledger=ledger,
            new_ledger=ledger,
            signals=signals,
            approved=True,
            fx_rate_usdjpy=160.0,
            fx_date="2027-01-01",
        )
        subj = build_email_subject("2027-01-01", actions, approved=True)
        self.assertIn("【売買なし】", subj)
        self.assertIn("決済接近: 7203.T", subj)

        worker_c = IntegrateWorker()
        md = worker_c.render_markdown_report(plan, signals, verification, ledger, trade_actions=actions)
        html = worker_c.render_html_report(plan, signals, verification, ledger, trade_actions=actions)

        # Must clearly report 0 new buys (1 held buy), show open position P&L, and omit New Buy section
        self.assertIn("新規BUY **0件**（ほか保有継続中のBUY 1件）", md)
        self.assertNotIn("新規買い候補の根拠", md)
        self.assertIn("全2項目クリア", md)
        self.assertIn("+7.18%", html)
        self.assertIn("BUY継続", html)
        self.assertIn("利確接近", html)
        self.assertIn("ソニーグループ", html)
        self.assertIn("AMZN Amazon", html)

    def test_action_day_renders_new_buy_card_with_phase2a_100k_sizing_and_failed_check_alert(self) -> None:
        plan = _make_plan()
        signals = [
            _make_signal("8058.T", "三菱商事", "JP", "JPY", "BUY", 5283.0, 95),
            _make_signal("SPY", "S&P 500 ETF", "US", "USD", "WATCH", 723.41, 60),
        ]
        prev_ledger = {"initial_capital_jpy": 1000000.0, "open_positions": {}, "closed_trades": [], "stats": {}}
        new_ledger = {
            "initial_capital_jpy": 1000000.0,
            "open_positions": {
                "8058.T": {
                    "symbol": "8058.T",
                    "name": "三菱商事",
                    "market": "JP",
                    "currency": "JPY",
                    "entry_date": "2027-01-01",
                    "entry_price": 5283.0,
                    "last_price": 5283.0,
                    "stop_loss": 4966.02,
                    "take_profit": 6075.45,
                    "position_size_pct": 15.0,
                    "unrealized_pnl_pct": 0.0,
                }
            },
            "closed_trades": [],
            "stats": {"open_count": 1, "closed_count": 0, "win_rate_pct": 0.0, "avg_closed_pnl_pct": 0.0},
        }
        verification = VerificationReport(
            approved=True,
            iteration=1,
            checks=[VerificationCheck("市場データ取得率 (>= 70%)", True, "2/2 (100%)")],
            summary="OK",
        )
        actions = compute_trade_actions(
            prev_ledger=prev_ledger,
            new_ledger=new_ledger,
            signals=signals,
            approved=True,
            fx_rate_usdjpy=160.0,
            fx_date="2027-01-01",
        )
        worker_c = IntegrateWorker()
        html = worker_c.render_html_report(plan, signals, verification, new_ledger, trade_actions=actions)
        md = worker_c.render_markdown_report(plan, signals, verification, new_ledger, trade_actions=actions)

        self.assertIn("今日やること：売買アクションあり", html)
        self.assertIn("10万円枠目安: 18株", html)
        self.assertIn("S株対応", html)
        self.assertIn("新規買い候補の根拠（1件）", md)

        # Also verify failed audit check surfaces red warning details
        bad_verif = VerificationReport(
            approved=False,
            iteration=2,
            checks=[VerificationCheck("市場データ取得率 (>= 70%)", False, "5/21 (23.8%)")],
            summary="NG",
        )
        bad_html = worker_c.render_html_report(plan, signals, bad_verif, new_ledger, trade_actions={**actions, "approved": False})
        self.assertIn("データ監査NG", bad_html)
        self.assertIn("5/21 (23.8%)", bad_html)


if __name__ == "__main__":
    unittest.main()
