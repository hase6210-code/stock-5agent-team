"""Actionable trade-timing detector, email banner/subject builder, and LINE Messaging API notifier.

Zero external dependencies (Python stdlib only).
"""

from __future__ import annotations

import html as _html
import json
import os
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from orchestrator.models import IntegratedSignal, VerificationReport

EXIT_REASON_LABELS = {
    "STOP_LOSS": "損切り (SL到達)",
    "TAKE_PROFIT": "利確 (TP到達)",
    "TIME_STOP": "期限決済 (75日TIME_STOP)",
}

DEFAULT_USDJPY = 150.0
USER_AGENT = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"


def fetch_usdjpy_rate(timeout: int = 8) -> Tuple[float, str]:
    """Fetch latest USD/JPY spot rate from Yahoo Finance with safe fallback."""
    url = "https://query1.finance.yahoo.com/v8/finance/chart/JPY=X?range=5d&interval=1d"
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        res = (data.get("chart", {}).get("result") or [None])[0]
        if res:
            ts = res.get("timestamp") or []
            closes = (res.get("indicators", {}).get("quote") or [{}])[0].get("close") or []
            for t, c in zip(reversed(ts), reversed(closes)):
                if c is not None and float(c) > 0:
                    d = datetime.fromtimestamp(t, tz=timezone.utc).strftime("%Y-%m-%d")
                    return round(float(c), 2), d
    except Exception:  # noqa: BLE001
        pass
    return DEFAULT_USDJPY, datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _next_business_day(date_str: str) -> str:
    try:
        d = datetime.strptime(date_str[:10], "%Y-%m-%d").date() + timedelta(days=1)
        while d.weekday() >= 5:
            d += timedelta(days=1)
        return d.isoformat()
    except Exception:  # noqa: BLE001
        return date_str[:10]


def _build_phase2a_buy_payload(
    *,
    symbol: str,
    name: str,
    market: str,
    currency: str,
    price: float,
    entry: float,
    stop_loss: float,
    take_profit: float,
    risk_reward: Optional[float],
    position_size_pct: float,
    confidence_score: Optional[int],
    already_held: bool,
    signal_date: str,
    fx_rate_usdjpy: float,
    fx_date: str,
    initial_capital_jpy: float,
    budget_100k_jpy: float = 100000.0,
) -> Dict[str, Any]:
    """Builds a Phase 2a-ready BUY signal entry without any private account balances."""
    fx = 1.0 if currency == "JPY" else fx_rate_usdjpy
    price_jpy = round(price * fx, 2)
    entry_jpy = round(entry * fx, 2)
    risk_per_share_jpy = round(max(0.0, (entry - stop_loss) * fx), 2)

    is_jp = market == "JP"
    lot_size = 100 if is_jp else 1
    # Tokyo Stock Exchange liquid large-caps in watchlist support SBI S-Kabu (1-share odd-lot)
    s_kabu_available = is_jp
    lot_cost_jpy = round(price_jpy * lot_size, 2)
    min_cost_jpy = price_jpy if (s_kabu_available or not is_jp) else lot_cost_jpy

    # 100k JPY Phase 2a budget sizing (unit = 1 share for US or S-Kabu JP, else 100-share lot)
    unit_shares = 1 if (s_kabu_available or not is_jp) else lot_size
    unit_cost = min_cost_jpy
    max_units = int(budget_100k_jpy // unit_cost) if unit_cost > 0 else 0
    shares_100k = max_units * unit_shares
    required_jpy = round(shares_100k * price_jpy, 2)
    budget_usage_pct = round((required_jpy / budget_100k_jpy) * 100.0, 2) if budget_100k_jpy > 0 else 0.0

    return {
        # Core & backward-compatible fields
        "symbol": symbol,
        "ticker": symbol,
        "name": name,
        "market": market,
        "currency": currency,
        "price": round(price, 4),
        "price_jpy": price_jpy,
        "fx_rate_usdjpy": fx_rate_usdjpy,
        "fx_date": fx_date,
        "lot_size": lot_size,
        "lot_cost_jpy": lot_cost_jpy,
        "min_cost_jpy": min_cost_jpy,
        "s_kabu_available": s_kabu_available,
        "entry": round(entry, 4),
        "entry_price": round(entry, 4),
        "stop_loss": round(stop_loss, 4),
        "take_profit": round(take_profit, 4),
        "risk_reward": risk_reward,
        "risk_per_share_jpy": risk_per_share_jpy,
        "position_size_pct": position_size_pct,
        "suggested_amount_jpy": round(initial_capital_jpy * (position_size_pct / 100.0)),
        "position_size_100k": {
            "shares": shares_100k,
            "required_jpy": required_jpy,
            "budget_usage_pct": budget_usage_pct,
        },
        "confidence_score": confidence_score,
        "already_held": already_held,
        "signal_date": signal_date,
        "valid_until": _next_business_day(signal_date),
    }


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


def _fmt_price(val: Optional[float], currency: str = "USD") -> str:
    if val is None:
        return "-"
    if currency == "JPY":
        return f"¥{val:,.0f}"
    return f"${val:,.2f}"


def compute_trade_actions(
    prev_ledger: Optional[Dict[str, Any]],
    new_ledger: Optional[Dict[str, Any]],
    signals: List[IntegratedSignal],
    approved: bool = True,
    initial_capital_jpy: float = 1000000.0,
    max_hold_days: int = 0,
    near_threshold_pct: float = 2.0,
    fx_rate_usdjpy: Optional[float] = None,
    fx_date: Optional[str] = None,
) -> Dict[str, Any]:
    """Computes concrete BUY / SELL / NEAR-LIMIT actions for today's run."""
    prev_open = (prev_ledger or {}).get("open_positions", {})
    prev_closed = (prev_ledger or {}).get("closed_trades", [])
    signal_map = {s.symbol: s for s in signals}

    if fx_rate_usdjpy is None or fx_date is None:
        fetched_fx, fetched_fx_date = fetch_usdjpy_rate()
        fx_rate_usdjpy = fx_rate_usdjpy if fx_rate_usdjpy is not None else fetched_fx
        fx_date = fx_date if fx_date is not None else fetched_fx_date

    today_fallback = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    new_buys: List[Dict[str, Any]] = []
    exits: List[Dict[str, Any]] = []
    near_alerts: List[Dict[str, Any]] = []

    if new_ledger is not None:
        new_open = new_ledger.get("open_positions", {})
        new_closed = new_ledger.get("closed_trades", [])
        cap = float(new_ledger.get("initial_capital_jpy", initial_capital_jpy))

        # Newly closed positions from today's ledger update
        for tr in new_closed[len(prev_closed) :]:
            sig = signal_map.get(tr["symbol"])
            currency = sig.currency if sig else prev_open.get(tr["symbol"], {}).get("currency", "USD")
            exits.append(
                {
                    "symbol": tr["symbol"],
                    "ticker": tr["symbol"],
                    "name": tr["name"],
                    "currency": currency,
                    "reason": tr["reason"],
                    "reason_ja": EXIT_REASON_LABELS.get(tr["reason"], tr["reason"]),
                    "entry_price": tr["entry_price"],
                    "exit_price": tr["exit_price"],
                    "pnl_pct": tr["pnl_pct"],
                }
            )

        # Newly opened BUY positions from today's ledger update
        for sym, pos in new_open.items():
            if sym not in prev_open:
                sig = signal_map.get(sym)
                pos_pct = float(pos.get("position_size_pct", 0.0))
                sig_date = (sig.as_of if sig and sig.as_of != "N/A" else pos.get("entry_date") or today_fallback)
                new_buys.append(
                    _build_phase2a_buy_payload(
                        symbol=sym,
                        name=pos["name"],
                        market=pos.get("market", sig.market if sig else "US"),
                        currency=pos.get("currency", sig.currency if sig else "USD"),
                        price=float(sig.close if sig and sig.close > 0 else pos["entry_price"]),
                        entry=float(pos["entry_price"]),
                        stop_loss=float(pos["stop_loss"]),
                        take_profit=float(pos["take_profit"]),
                        risk_reward=sig.risk_reward if sig else None,
                        position_size_pct=pos_pct,
                        confidence_score=sig.confidence_score if sig else None,
                        already_held=False,
                        signal_date=sig_date,
                        fx_rate_usdjpy=fx_rate_usdjpy,
                        fx_date=fx_date,
                        initial_capital_jpy=cap,
                    )
                )
        active_positions = new_open
    else:
        # Dry-run or unapproved run: compute hypothetical actions without mutating ledger
        cap = float((prev_ledger or {}).get("initial_capital_jpy", initial_capital_jpy))
        closed_syms = set()
        for sym, pos in prev_open.items():
            sig = signal_map.get(sym)
            if not sig or sig.close <= 0:
                continue
            reason = None
            if sig.close <= pos["stop_loss"]:
                reason = "STOP_LOSS"
            elif sig.close >= pos["take_profit"]:
                reason = "TAKE_PROFIT"
            elif max_hold_days > 0 and _weekdays_between(pos.get("entry_date", ""), sig.as_of) >= max_hold_days:
                reason = "TIME_STOP"
            if reason:
                pnl_pct = round(((sig.close - pos["entry_price"]) / pos["entry_price"]) * 100.0, 2)
                exits.append(
                    {
                        "symbol": sym,
                        "ticker": sym,
                        "name": pos["name"],
                        "currency": pos.get("currency", sig.currency),
                        "reason": reason,
                        "reason_ja": EXIT_REASON_LABELS.get(reason, reason),
                        "entry_price": pos["entry_price"],
                        "exit_price": sig.close,
                        "pnl_pct": pnl_pct,
                    }
                )
                closed_syms.add(sym)

        if approved:
            for sig in signals:
                if (
                    sig.action == "BUY"
                    and sig.symbol not in prev_open
                    and sig.entry_price
                    and sig.stop_loss
                    and sig.take_profit
                ):
                    pos_pct = float(sig.position_size_pct or 0.0)
                    sig_date = sig.as_of if sig.as_of and sig.as_of != "N/A" else today_fallback
                    new_buys.append(
                        _build_phase2a_buy_payload(
                            symbol=sig.symbol,
                            name=sig.name,
                            market=sig.market,
                            currency=sig.currency,
                            price=float(sig.close),
                            entry=float(sig.entry_price),
                            stop_loss=float(sig.stop_loss),
                            take_profit=float(sig.take_profit),
                            risk_reward=sig.risk_reward,
                            position_size_pct=pos_pct,
                            confidence_score=sig.confidence_score,
                            already_held=False,
                            signal_date=sig_date,
                            fx_rate_usdjpy=fx_rate_usdjpy,
                            fx_date=fx_date,
                            initial_capital_jpy=cap,
                        )
                    )
        active_positions = {k: v for k, v in prev_open.items() if k not in closed_syms}

    # Build full Phase 2a BUY signal table (both new & already-held BUY signals)
    buy_signals: List[Dict[str, Any]] = []
    for sig in signals:
        if sig.action == "BUY" and sig.entry_price and sig.stop_loss and sig.take_profit:
            sig_date = sig.as_of if sig.as_of and sig.as_of != "N/A" else today_fallback
            buy_signals.append(
                _build_phase2a_buy_payload(
                    symbol=sig.symbol,
                    name=sig.name,
                    market=sig.market,
                    currency=sig.currency,
                    price=float(sig.close),
                    entry=float(sig.entry_price),
                    stop_loss=float(sig.stop_loss),
                    take_profit=float(sig.take_profit),
                    risk_reward=sig.risk_reward,
                    position_size_pct=float(sig.position_size_pct or 0.0),
                    confidence_score=sig.confidence_score,
                    already_held=sig.symbol in prev_open,
                    signal_date=sig_date,
                    fx_rate_usdjpy=fx_rate_usdjpy,
                    fx_date=fx_date,
                    initial_capital_jpy=cap,
                )
            )

    # Check remaining open positions for proximity to SL / TP (within near_threshold_pct)
    for sym, pos in active_positions.items():
        if any(b["symbol"] == sym for b in new_buys):
            continue
        sig = signal_map.get(sym)
        price = sig.close if (sig and sig.close > 0) else float(pos.get("last_price", 0.0))
        if price <= 0:
            continue
        sl = float(pos.get("stop_loss", 0.0))
        tp = float(pos.get("take_profit", 0.0))
        dist_sl_pct = ((price - sl) / price) * 100.0 if sl > 0 else 999.0
        dist_tp_pct = ((tp - price) / price) * 100.0 if tp > 0 else 999.0
        if 0 < dist_sl_pct <= near_threshold_pct:
            near_alerts.append(
                {
                    "symbol": sym,
                    "name": pos["name"],
                    "currency": pos.get("currency", "USD"),
                    "kind": "NEAR_SL",
                    "kind_ja": f"損切りラインまであと {dist_sl_pct:.1f}%",
                    "last_price": price,
                    "target_price": sl,
                }
            )
        elif 0 < dist_tp_pct <= near_threshold_pct:
            near_alerts.append(
                {
                    "symbol": sym,
                    "name": pos["name"],
                    "currency": pos.get("currency", "USD"),
                    "kind": "NEAR_TP",
                    "kind_ja": f"利確ラインまであと {dist_tp_pct:.1f}%",
                    "last_price": price,
                    "target_price": tp,
                }
            )

    # Already-held BUY signals (for clarity so user knows why a BUY table row isn't a "new buy")
    held_buy_symbols = [s.symbol for s in signals if s.action == "BUY" and s.symbol in prev_open]

    return {
        "has_action": bool(new_buys or exits),
        "approved": approved,
        "fx_rate_usdjpy": fx_rate_usdjpy,
        "fx_date": fx_date,
        "buy_signals": buy_signals,
        "new_buys": new_buys,
        "exits": exits,
        "near_alerts": near_alerts,
        "held_buy_symbols": held_buy_symbols,
        "open_count": len(active_positions),
    }


def build_email_subject(date_str: str, actions: Dict[str, Any], approved: bool) -> str:
    """Creates an immediately scannable email subject distinguishing action vs no-action days."""
    buys = actions.get("new_buys", [])
    exits = actions.get("exits", [])
    nears = actions.get("near_alerts", [])
    open_count = int(actions.get("open_count", 0))

    if not approved:
        return f"【要確認・売買保留】{date_str} Verifier監査未承認（エントリー見送り）"

    if buys or exits:
        parts: List[str] = []
        syms: List[str] = []
        if buys:
            parts.append(f"新規BUY {len(buys)}件")
            syms.extend(b["symbol"] for b in buys[:2])
        if exits:
            parts.append(f"売り決済 {len(exits)}件")
            syms.extend(e["symbol"] for e in exits[:2])
        sym_hint = "・".join(syms[:3])
        return f"【要売買】{date_str} {' / '.join(parts)}（{sym_hint}）"

    if open_count > 0:
        if nears:
            near_syms = "・".join(n["symbol"] for n in nears[:2])
            return f"【売買なし】{date_str} 保有{open_count}銘柄を継続（決済接近: {near_syms}）"
        return f"【売買なし】{date_str} 保有{open_count}銘柄を継続（新規・決済なし）"
    return f"【売買なし】{date_str} 様子見（BUY候補・保有ポジションなし）"


def _format_phase2a_hint(b: Dict[str, Any]) -> str:
    p100 = b.get("position_size_100k") or {}
    shares = int(p100.get("shares", 0))
    req_jpy = float(p100.get("required_jpy", 0.0))
    s_kabu = bool(b.get("s_kabu_available", False))
    unit_note = "・S株対応" if (b.get("market") == "JP" and s_kabu) else ""
    if shares > 0:
        return f"10万円枠目安: {shares}株（約 ¥{req_jpy:,.0f}{unit_note}）"
    min_cost = float(b.get("min_cost_jpy", 0.0))
    if min_cost > 0:
        return f"最小購入目安: 約 ¥{min_cost:,.0f}（10万円枠超過）"
    return f"推奨枠 {b.get('position_size_pct', 0)}%（目安 ¥{b.get('suggested_amount_jpy', 0):,}）"


def build_action_banner_md(actions: Dict[str, Any]) -> List[str]:
    """Renders top-of-report Markdown section highlighting concrete trade actions."""
    buys = actions.get("new_buys", [])
    exits = actions.get("exits", [])
    nears = actions.get("near_alerts", [])
    open_count = int(actions.get("open_count", 0))

    lines: List[str] = ["## 0. 今日やること（結論）", ""]
    if not actions.get("approved", True):
        lines.append("> **⚠️【売買見送り】** 独立監査（Verifier）に未合格の項目があるため、本日の新規エントリーは見送りです。")
        lines.append("")
        return lines

    if not buys and not exits:
        lines.append(
            f"> **✅【売買なし】** 今日やることはありません（新規買い・売り決済なし ／ 保有中 {open_count}銘柄を継続）。"
        )
    else:
        if buys:
            lines.append(f"### 🟢 今日買う銘柄（新規BUY: {len(buys)}件）")
            for b in buys:
                cur = b.get("currency", "USD")
                p2a = _format_phase2a_hint(b)
                lines.append(
                    f"- **{b['symbol']} {b['name']}**（スコア {b.get('confidence_score', '-')}）\n"
                    f"  - 買値目安 **{_fmt_price(b['entry_price'], cur)}** ｜ 損切り(SL) {_fmt_price(b['stop_loss'], cur)} "
                    f"｜ 利確(TP) {_fmt_price(b['take_profit'], cur)}（R:R 1:{b.get('risk_reward', '-')}）\n"
                    f"  - {p2a}"
                )
            lines.append("")
        if exits:
            lines.append(f"### 🔴 今日売る銘柄（決済シグナル: {len(exits)}件）")
            for e in exits:
                cur = e.get("currency", "USD")
                lines.append(
                    f"- **{e['symbol']} {e['name']}**【{e['reason_ja']}】: "
                    f"買値 {_fmt_price(e['entry_price'], cur)} → 決済 {_fmt_price(e['exit_price'], cur)} "
                    f"(**{e['pnl_pct']:+.2f}%**)"
                )
            lines.append("")

    if nears:
        lines.append("### 🟡 もうすぐ決済ライン（2%以内）")
        for n in nears:
            cur = n.get("currency", "USD")
            lines.append(
                f"- **{n['symbol']} {n['name']}**: {n['kind_ja']} "
                f"（現在 {_fmt_price(n['last_price'], cur)} ／ 目標ライン {_fmt_price(n['target_price'], cur)}）"
            )
    lines.append("")
    return lines


def build_action_banner_html(actions: Dict[str, Any]) -> str:
    """Renders an unmistakable, smartphone-friendly top conclusion card for HTML email reports."""
    buys = actions.get("new_buys", [])
    exits = actions.get("exits", [])
    nears = actions.get("near_alerts", [])
    open_count = int(actions.get("open_count", 0))

    if not actions.get("approved", True):
        return (
            "<div style='border:2px solid #cf222e;background:#fff1f2;border-radius:12px;padding:14px 16px;margin:12px 0;'>"
            "<div style='font-weight:800;font-size:16px;color:#cf222e;'>⚠️ 今日やること：見送り（データ監査NG）</div>"
            "<div style='font-size:13px;color:#57606a;margin-top:4px;'>独立監査（Verifier）で要確認項目が検出されたため、本日の新規エントリーは見送ります。</div>"
            "</div>"
        )

    near_html = ""
    if nears:
        items = "".join(
            f"<li style='margin-bottom:3px;'><strong>{_html.escape(n['symbol'])} {_html.escape(n['name'])}</strong>："
            f"{_html.escape(n['kind_ja'])}（現在 {_html.escape(_fmt_price(n['last_price'], n['currency']))} "
            f"／ ライン {_html.escape(_fmt_price(n['target_price'], n['currency']))}）</li>"
            for n in nears
        )
        near_html = (
            "<div style='margin-top:10px;padding:8px 10px;background:#fef9c3;border-radius:8px;font-size:12.5px;color:#854d0e;'>"
            "<strong>🟡 もうすぐ決済ライン（2%以内）</strong>"
            f"<ul style='margin:4px 0 0 18px;padding:0;'>{items}</ul></div>"
        )

    if not buys and not exits:
        return (
            "<div style='border:1px solid #cbd5e1;background:#f8fafc;border-radius:12px;padding:14px 16px;margin:12px 0;'>"
            "<div style='font-weight:800;font-size:16px;color:#0f172a;'>✅ 今日やること：なし（様子見）</div>"
            f"<div style='font-size:13px;color:#475569;margin-top:4px;'>新規の買い・売り決済ともにありません。現在保有中の <strong>{open_count}銘柄</strong> をそのまま継続します。</div>"
            f"{near_html}"
            "</div>"
        )

    blocks: List[str] = [
        "<div style='border:2px solid #d97706;background:#fffbeb;border-radius:12px;padding:14px 16px;margin:12px 0;'>",
        "<div style='font-weight:800;font-size:16px;color:#b45309;margin-bottom:10px;'>🚨 今日やること：売買アクションあり</div>",
    ]
    if buys:
        blocks.append(f"<div style='font-weight:700;font-size:13.5px;color:#15803d;margin-bottom:6px;'>🟢 新規で買う候補（{len(buys)}件）</div>")
        for b in buys:
            cur = b.get("currency", "USD")
            p2a = _format_phase2a_hint(b)
            blocks.append(
                "<div style='background:#ffffff;border:1px solid #bbf7d0;border-radius:8px;padding:10px 12px;margin-bottom:8px;font-size:13px;'>"
                f"<div style='font-weight:800;font-size:14px;color:#14532d;'>{_html.escape(b['symbol'])} {_html.escape(b['name'])} "
                f"<span style='font-weight:600;font-size:12px;color:#15803d;'>（スコア {b.get('confidence_score', '-')}）</span></div>"
                f"<div style='margin-top:4px;'>買値目安: <strong>{_html.escape(_fmt_price(b['entry_price'], cur))}</strong> ｜ "
                f"損切り(SL): <span style='color:#cf222e;font-weight:600;'>{_html.escape(_fmt_price(b['stop_loss'], cur))}</span> ｜ "
                f"利確(TP): <span style='color:#15803d;font-weight:600;'>{_html.escape(_fmt_price(b['take_profit'], cur))}</span> "
                f"<span style='color:#57606a;font-size:12px;'>(R:R 1:{b.get('risk_reward', '-')})</span></div>"
                f"<div style='margin-top:3px;font-size:12px;color:#475569;'>{_html.escape(p2a)}</div>"
                "</div>"
            )

    if exits:
        blocks.append(f"<div style='font-weight:700;font-size:13.5px;color:#b91c1c;margin:8px 0 6px;'>🔴 今日売る銘柄（{len(exits)}件）</div>")
        for e in exits:
            cur = e.get("currency", "USD")
            pnl_color = "#15803d" if e["pnl_pct"] >= 0 else "#b91c1c"
            blocks.append(
                "<div style='background:#ffffff;border:1px solid #fecaca;border-radius:8px;padding:10px 12px;margin-bottom:8px;font-size:13px;'>"
                f"<div style='font-weight:800;color:#7f1d1d;'>{_html.escape(e['symbol'])} {_html.escape(e['name'])} "
                f"<span style='font-size:12px;background:#fee2e2;color:#991b1b;padding:2px 6px;border-radius:4px;'>{_html.escape(e['reason_ja'])}</span></div>"
                f"<div style='margin-top:4px;'>買値 {_html.escape(_fmt_price(e['entry_price'], cur))} &rarr; "
                f"決済 <strong>{_html.escape(_fmt_price(e['exit_price'], cur))}</strong> "
                f"(<strong style='color:{pnl_color};'>{e['pnl_pct']:+.2f}%</strong>)</div>"
                "</div>"
            )

    if near_html:
        blocks.append(near_html)

    blocks.append("</div>")
    return "".join(blocks)


def build_line_message(
    date_str: str,
    actions: Dict[str, Any],
    verification: VerificationReport,
    signals: List[IntegratedSignal],
    dashboard_url: str = "",
) -> str:
    """Builds a concise, mobile-first LINE push notification (plain text, zero Markdown)."""
    spy = next((s for s in signals if s.symbol == "SPY"), None)
    spy_line = f"SPY地合い：{spy.trend}（{spy.close:,.2f}）" if spy else ""

    buys = actions.get("new_buys", [])
    exits = actions.get("exits", [])
    nears = actions.get("near_alerts", [])
    open_count = int(actions.get("open_count", 0))

    lines: List[str] = []
    if not verification.approved:
        lines.append(f"⚠️【要確認・売買保留】{date_str}")
        lines.append("Verifier監査に未合格のため、本日の新規エントリーは見送りです。")
    elif buys or exits:
        summary_tags: List[str] = []
        if buys:
            summary_tags.append(f"新規BUY {len(buys)}件")
        if exits:
            summary_tags.append(f"売り {len(exits)}件")
        lines.append(f"🚨【要売買】{date_str} {'・'.join(summary_tags)}")
        if spy_line:
            lines.append(spy_line)

        if buys:
            lines.append("")
            lines.append(f"🟢 今日買う銘柄（{len(buys)}件）")
            for b in buys[:4]:
                cur = b.get("currency", "USD")
                lines.append(f"・{b['symbol']} {b['name']}")
                lines.append(
                    f"  買値目安 {_fmt_price(b['entry_price'], cur)} / SL {_fmt_price(b['stop_loss'], cur)} / TP {_fmt_price(b['take_profit'], cur)}"
                )
                lines.append(
                    f"  R:R 1:{b.get('risk_reward', '-')} / 推奨枠 {b['position_size_pct']}%（目安 ¥{b['suggested_amount_jpy']:,}）"
                )
            if len(buys) > 4:
                lines.append(f"  ※他 {len(buys) - 4}件はレポート参照")

        if exits:
            lines.append("")
            lines.append(f"🔴 今日売る銘柄（{len(exits)}件）")
            for e in exits[:4]:
                cur = e.get("currency", "USD")
                lines.append(f"・{e['symbol']} {e['name']}【{e['reason_ja']}】")
                lines.append(
                    f"  {_fmt_price(e['entry_price'], cur)} → {_fmt_price(e['exit_price'], cur)} ({e['pnl_pct']:+.2f}%)"
                )
    else:
        lines.append(f"✅【売買なし】{date_str} 株式シグナル")
        lines.append(f"新規BUY・売り決済はありません（保有中 {open_count}銘柄を継続）。")
        if spy_line:
            lines.append(spy_line)

    if nears:
        lines.append("")
        lines.append("🟡 決済ライン接近（2%以内）")
        for n in nears[:3]:
            lines.append(f"・{n['symbol']} {n['name']}：{n['kind_ja']}")

    if dashboard_url:
        lines.append("")
        lines.append(f"📊 ダッシュボード：{dashboard_url}")

    lines.append("※最終的な投資判断はご自身で行ってください")
    return "\n".join(lines)


def send_line_push(
    text_message: str,
    channel_access_token: Optional[str] = None,
    user_id: Optional[str] = None,
    timeout: int = 15,
) -> bool:
    """Sends a push text message via LINE Messaging API (stdlib only).

    Required env vars:
      LINE_CHANNEL_ACCESS_TOKEN
      LINE_USER_ID (single userId, or comma-separated multiple userIds)
    """
    token = (channel_access_token or os.environ.get("LINE_CHANNEL_ACCESS_TOKEN") or "").strip()
    raw_ids = (user_id or os.environ.get("LINE_USER_ID") or "").strip()
    if not token or not raw_ids:
        print("[line] LINE_CHANNEL_ACCESS_TOKEN or LINE_USER_ID is not set; skipping LINE push.")
        return False

    targets = [uid.strip() for uid in raw_ids.split(",") if uid.strip()]
    if not targets:
        return False

    url = "https://api.line.me/v2/bot/message/push"
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {token}",
    }

    sent_any = False
    for to_id in targets:
        payload = json.dumps(
            {
                "to": to_id,
                "messages": [{"type": "text", "text": text_message[:4900]}],
            },
            ensure_ascii=False,
        ).encode("utf-8")
        req = urllib.request.Request(url, data=payload, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                if 200 <= resp.status < 300:
                    sent_any = True
                    print(f"[line] Sent LINE push notification (status={resp.status})")
        except (urllib.error.URLError, TimeoutError, ValueError) as exc:
            print(f"[line] Failed to send LINE push notification: {exc}")

    return sent_any
