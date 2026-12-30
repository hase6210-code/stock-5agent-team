#!/usr/bin/env python3
"""Export QuantStats-ready daily_returns.csv and trades.csv from the fixed 5Y backtest.

Does NOT modify scripts/eval_5y_backtest.py (locked); imports its cache/precompute helpers
and replays the exact same strategy rules from config/brief.json to produce:
  - daily_returns.csv : date,return (UTF-8, ascending, decimal 0.01 = 1%)
  - trades.csv        : entry_date,exit_date,ticker,side,entry_price,exit_price,
                        shares,pnl_jpy,return_pct,holding_days,exit_reason
                        (exit_reason in {TP, SL, TIME_STOP}; return_pct as decimal)
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
import urllib.request
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Tuple

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(PROJECT_ROOT / "scripts"))

import eval_5y_backtest as ev  # noqa: E402

DEFAULT_USDJPY = 150.0


def fetch_usdjpy_rate(timeout: int = 10) -> Tuple[float, str]:
    """Fetch latest USD/JPY rate from Yahoo Finance with safe fallback."""
    url = "https://query1.finance.yahoo.com/v8/finance/chart/JPY=X?range=5d&interval=1d"
    req = urllib.request.Request(url, headers={"User-Agent": ev.USER_AGENT})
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


def _simulate_ticker_detailed(
    ticker: str,
    currency: str,
    bars: List[Dict[str, Any]],
    pre: Dict[str, List[float]],
    params: Dict[str, Any],
    usdjpy: float,
    notional_per_trade_jpy: float = 100000.0,
) -> Tuple[Dict[str, float], List[Dict[str, Any]]]:
    """Replay strategy over the full 5Y history and return per-date daily returns & trades."""
    sma_fast = int(params.get("sma_fast", 20))
    sma_slow = int(params.get("sma_slow", 50))
    use_sma200 = bool(params.get("use_sma200_filter", False))
    rsi_min = float(params.get("rsi_min", 45.0))
    rsi_max = float(params.get("avoid_overbought_rsi", 72.0))
    use_macd = bool(params.get("use_macd_filter", False))
    stop_mult = float(params.get("stop_loss_atr_multiplier", 2.0))
    tp_mult = float(params.get("take_profit_atr_multiplier", 3.5))
    trail_mult = float(params.get("trailing_stop_atr", 0.0))
    max_hold = int(params.get("max_hold_days", 0))
    min_vol_ratio = float(params.get("min_vol_ratio", 0.0))

    ps_c, ps_v = pre["ps_c"], pre["ps_v"]
    rsi_s, atr_s = pre["rsi"], pre["atr"]
    macd_s, macd_sig_s = pre["macd"], pre["macd_sig"]

    fx = 1.0 if currency == "JPY" else usdjpy
    daily_ret: Dict[str, float] = {}
    trades: List[Dict[str, Any]] = []

    in_pos = False
    entry_price = 0.0
    entry_date = ""
    stop = 0.0
    target = 0.0
    high_since_entry = 0.0
    hold_days = 0
    prev_mark = 0.0

    begin = max(sma_slow, 200 if use_sma200 else 50)
    end_idx = len(bars)

    for i in range(begin, end_idx):
        b = bars[i]
        date_str = b["d"]

        if in_pos:
            hold_days += 1
            high_since_entry = max(high_since_entry, b["h"])
            if trail_mult > 0 and atr_s[i] > 0:
                stop = max(stop, high_since_entry - trail_mult * atr_s[i])

            exit_price = None
            exit_reason = None
            if b["l"] <= stop:
                exit_price = stop
                exit_reason = "SL"
            elif b["h"] >= target:
                exit_price = target
                exit_reason = "TP"
            elif max_hold > 0 and hold_days >= max_hold:
                exit_price = b["c"]
                exit_reason = "TIME_STOP"
            elif i == end_idx - 1:
                exit_price = b["c"]
                exit_reason = "TIME_STOP"

            if exit_price is not None and exit_reason is not None:
                # Apply half round-trip cost on exit (half applied on entry day)
                step_ret = (exit_price / prev_mark) - 1.0 - (ev.ROUND_TRIP_COST / 2.0)
                daily_ret[date_str] = step_ret

                net_ret = (exit_price - entry_price) / entry_price - ev.ROUND_TRIP_COST
                entry_jpy = entry_price * fx
                shares = max(1, int(notional_per_trade_jpy // max(entry_jpy, 1.0)))
                pnl_jpy = round(shares * entry_jpy * net_ret, 2)

                trades.append(
                    {
                        "entry_date": entry_date,
                        "exit_date": date_str,
                        "ticker": ticker,
                        "side": "LONG",
                        "entry_price": round(entry_price, 4),
                        "exit_price": round(exit_price, 4),
                        "shares": shares,
                        "pnl_jpy": pnl_jpy,
                        "return_pct": round(net_ret, 6),
                        "holding_days": hold_days,
                        "exit_reason": exit_reason,
                    }
                )
                in_pos = False
            else:
                daily_ret[date_str] = (b["c"] / prev_mark) - 1.0
                prev_mark = b["c"]
            continue

        # Flat day
        daily_ret[date_str] = 0.0

        sf = ev._sma_at(ps_c, i, sma_fast)
        ss = ev._sma_at(ps_c, i, sma_slow)
        if sf is None or ss is None:
            continue
        c = b["c"]
        if not (c > sf and sf > ss):
            continue
        if use_sma200:
            s200 = ev._sma_at(ps_c, i, 200)
            if s200 is None or c <= s200:
                continue
        if not (rsi_min <= rsi_s[i] < rsi_max):
            continue
        if use_macd and not (macd_s[i] > macd_sig_s[i]):
            continue
        if min_vol_ratio > 0:
            avg_v = ev._sma_at(ps_v, i, 20)
            if avg_v is None or avg_v <= 0 or (b["v"] / avg_v) < min_vol_ratio:
                continue
        a = atr_s[i]
        if a <= 0:
            continue

        in_pos = True
        entry_price = c
        entry_date = date_str
        prev_mark = c
        high_since_entry = c
        hold_days = 0
        stop = c - stop_mult * a
        target = c + tp_mult * a
        # Half round-trip cost on entry
        daily_ret[date_str] = -(ev.ROUND_TRIP_COST / 2.0)

    return daily_ret, trades


def export_artifacts(out_dir: Path, fetch_cache: bool = False) -> Dict[str, Any]:
    if fetch_cache or not ev.CACHE_PATH.exists():
        cache = ev.build_cache()
    else:
        cache = json.loads(ev.CACHE_PATH.read_text(encoding="utf-8"))

    wl = json.loads((PROJECT_ROOT / "config" / "watchlist.json").read_text(encoding="utf-8"))
    currency_map = {
        item["symbol"]: item.get("currency", "USD")
        for entries in wl.get("markets", {}).values()
        for item in entries
    }

    brief = json.loads((PROJECT_ROOT / "config" / "brief.json").read_text(encoding="utf-8"))
    params = dict(brief.get("risk_constraints", {}))
    params.update(brief.get("strategy_params", {}))

    usdjpy, fx_date = fetch_usdjpy_rate()

    per_date_returns: Dict[str, List[float]] = defaultdict(list)
    all_trades: List[Dict[str, Any]] = []
    valid_tickers = 0

    for sym, bars in cache.items():
        if len(bars) < 300:
            continue
        valid_tickers += 1
        pre = ev._precompute(bars)
        d_ret, t_list = _simulate_ticker_detailed(
            ticker=sym,
            currency=currency_map.get(sym, "USD"),
            bars=bars,
            pre=pre,
            params=params,
            usdjpy=usdjpy,
        )
        for d, r in d_ret.items():
            per_date_returns[d].append(r)
        all_trades.extend(t_list)

    out_dir.mkdir(parents=True, exist_ok=True)
    daily_csv = out_dir / "daily_returns.csv"
    trades_csv = out_dir / "trades.csv"

    # Equal-weight portfolio daily return across all evaluated tickers
    sorted_dates = sorted(per_date_returns.keys())
    with daily_csv.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["date", "return"])
        for d in sorted_dates:
            vals = per_date_returns[d]
            port_ret = sum(vals) / max(valid_tickers, 1)
            writer.writerow([d, f"{port_ret:.8f}"])

    all_trades.sort(key=lambda t: (t["exit_date"], t["entry_date"], t["ticker"]))
    trade_cols = [
        "entry_date",
        "exit_date",
        "ticker",
        "side",
        "entry_price",
        "exit_price",
        "shares",
        "pnl_jpy",
        "return_pct",
        "holding_days",
        "exit_reason",
    ]
    with trades_csv.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=trade_cols)
        writer.writeheader()
        for tr in all_trades:
            writer.writerow(tr)

    wins = sum(1 for t in all_trades if t["return_pct"] > 0)
    summary = {
        "out_dir": str(out_dir),
        "daily_returns_csv": str(daily_csv),
        "trades_csv": str(trades_csv),
        "trading_days": len(sorted_dates),
        "total_trades": len(all_trades),
        "win_rate_decimal": round(wins / len(all_trades), 4) if all_trades else 0.0,
        "fx_rate_usdjpy": usdjpy,
        "fx_date": fx_date,
    }
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Export QuantStats-ready CSV artifacts from 5Y backtest.")
    parser.add_argument(
        "--out-dir",
        default=f"logs/eval_artifacts/{datetime.now(timezone.utc).strftime('%Y-%m-%d')}",
        help="Output directory for daily_returns.csv and trades.csv",
    )
    parser.add_argument("--fetch-cache", action="store_true", help="Refresh 5Y OHLCV cache before exporting")
    args = parser.parse_args()

    out_dir = Path(args.out_dir)
    if not out_dir.is_absolute():
        out_dir = PROJECT_ROOT / out_dir

    summary = export_artifacts(out_dir, fetch_cache=args.fetch_cache)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
