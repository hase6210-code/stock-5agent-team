"""Planner Agent (Brain): Decomposes brief into 4-line worker contracts and replans on Skeptic rework."""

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
        rejected_symbols: Optional[List[str]] = None,
        markets_filter: Optional[List[str]] = None,
        outlook_2027: Optional[Dict[str, Any]] = None,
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
                        theme=item.get("theme", "QUALITY_VALUE"),
                    )
                )

        risk_constraints = dict(brief.get("risk_constraints", {}))
        replan_notes = None
        exclude_buy = list(dict.fromkeys(rejected_symbols or []))

        # Cost-aware & safety-aware replanning when Skeptic/Verifier rejects outputs
        if iteration > 1 and (rework_instructions or exclude_buy):
            replan_notes = " / ".join(rework_instructions or [])
            risk_constraints["strict_mode"] = True
            risk_constraints["min_risk_reward_ratio"] = max(
                float(risk_constraints.get("min_risk_reward_ratio", 1.5)), 1.6
            )

        # Structured 4-line worker briefs (OWNS / NEVER / DONE WHEN / REPORT)
        assignments = {
            "worker_a_quant": {
                "OWNS": f"1年日足OHLCV取得・SMA/RSI/MACD/ATR算出・1年バックテスト実行（{len(tickers)}銘柄）および2027マクロ指標（^TNX・CL=F）取得",
                "NEVER": "ニュース感情判定・仮想台帳の更新・最終承認判断に触れない",
                "DONE WHEN": "全銘柄の指標・120日チャート履歴・1年BT結果およびマクロ指標スナップショットを算出完了",
                "REPORT": "List[TechnicalResult] と MacroSnapshot を Worker C および Skeptic へ提出",
            },
            "worker_b_research": {
                "OWNS": f"最新ヘッドライン取得・センチメント判定・警戒フラグ検知（{len(tickers)}銘柄、AI設備投資削減・信用悪化リスク含む）",
                "NEVER": "株価指標や損切り/利確水準の計算・仮想台帳の更新に触れない",
                "DONE WHEN": "全銘柄のヘッドライン解析とリスクフラグ（下方修正/不祥事/急落/CapEx削減/信用悪化）抽出完了",
                "REPORT": "List[ResearchResult] を Worker C および Skeptic へ提出",
            },
            "worker_c_integrate": {
                "OWNS": "定量＋ニュース＋2027テーマ統合・マクロ警告時の非防衛株抑制・BIG_TECH_AI集中上限管理・仮想台帳更新・レポート/ダッシュボード生成",
                "NEVER": "Skeptic の承認前に仮想売買台帳を書き換えない・却下銘柄を BUY に戻さない",
                "DONE WHEN": "IntegratedSignal 一覧および各種レポート成果物を生成完了",
                "REPORT": "List[IntegratedSignal] を Skeptic へ提出",
            },
            "verifier_skeptic": {
                "OWNS": "全10項目の独立監査（データ率・価格整合性・R:R・RSI・リスク枠・1年BT証拠・SPY地合い・2027 3大マクロ警告・BIG_TECH_AI集中リスク）",
                "NEVER": "自分でシグナルや価格を直接書き換えない（証拠不足は必ず Planner へ差し戻す）",
                "DONE WHEN": "全10項目の PASS/FAIL と証拠・却下銘柄リストを確定",
                "REPORT": "VerificationReport (approved / rejected_symbols / rework_instructions) を Planner へ返却",
            },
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
            exclude_buy_symbols=exclude_buy,
            outlook_2027=outlook_2027 or {},
        )
