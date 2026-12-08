#!/usr/bin/env python3
"""FIXED EVALUATION HARNESS (DO NOT MODIFY DURING AUTORESEARCH).

Evaluates strategy parameters in config/brief.json across 5 years of daily OHLCV
for all watchlist tickers, split strictly into:
  - In-Sample (IS): first 70% (~3.5 years)
  - Out-of-Sample (OOS): last 30% (~1.5 years)

Includes 0.10% round-trip friction per trade to prevent over-trading bias.
"""

import argparse
import json
import sys
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CACHE_PATH = PROJECT_ROOT / ".cache" / "ohlcv_5y.json"
USER_AGENT = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"
ROUND_TRIP_COST = 0.001  # 0.10% slippage + commission


def fetch_5y_bars(symbol: str, timeout: int = 20) -> List[Dict[str, Any]]:
    encoded = urllib.parse.quote(symbol, safe="")
    url = (
        f"https://query1.finance.yahoo.com/v8/finance/chart/{encoded}"
        "?range=5y&interval=1d&includePrePost=false"
    )
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    result = (data.get("chart", {}).get("result") or [None])[0]
    if not result:
        raise ValueError(f"No 5Y data for {symbol}")
    timestamps = result.get("timestamp") or []
    quote = (result.get("indicators", {}).get("quote") or [{}])[0]
    opens, highs, lows, closes, vols = (
        quote.get("open") or [],
        quote.get("high") or [],
        quote.get("low") or [],
        quote.get("close") or [],
        quote.get("volume") or [],
    )
    bars: List[Dict[str, Any]] = []
    for i, ts in enumerate(timestamps):
        if i >= len(closes):
            break
        o, h, l, c, v = opens[i], highs[i], lows[i], closes[i], vols[i]
        if None in (o, h, l, c):
            continue
        bars.append(
            {
                "d": datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d"),
                "o": float(o),
                "h": float(h),
                "l": float(l),
                "c": float(c),
                "v": float(v or 0),
            }
        )
    return bars


def build_cache() -> Dict[str, List[Dict[str, Any]]]:
    wl = json.loads((PROJECT_ROOT / "config" / "watchlist.json").read_text(encoding="utf-8"))
    symbols = [item["symbol"] for entries in wl["markets"].values() for item in entries]
    cache: Dict[str, List[Dict[str, Any]]] = {}
    with ThreadPoolExecutor(max_workers=6) as pool:
        futs = {pool.submit(fetch_5y_bars, sym): sym for sym in symbols}
        for fut in as_completed(futs):
            sym = futs[fut]
            cache[sym] = fut.result()
    CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    CACHE_PATH.write_text(json.dumps(cache), encoding="utf-8")
    return cache


def _precompute(bars: List[Dict[str, Any]]) -> Dict[str, List[float]]:
    closes = [b["c"] for b in bars]
    vols = [b["v"] for b in bars]
    n = len(bars)

    # RSI14 series
    rsi = [50.0] * n
    if n > 15:
        gains = [max(closes[i] - closes[i - 1], 0.0) for i in range(1, n)]
        losses = [max(closes[i - 1] - closes[i], 0.0) for i in range(1, n)]
        ag = sum(gains[:14]) / 14.0
        al = sum(losses[:14]) / 14.0
        rsi[14] = 100.0 if al == 0 else 100.0 - 100.0 / (1.0 + ag / al)
        for i in range(14, len(gains)):
            ag = (ag * 13.0 + gains[i]) / 14.0
            al = (al * 13.0 + losses[i]) / 14.0
            rsi[i + 1] = 100.0 if al == 0 else 100.0 - 100.0 / (1.0 + ag / al)

    # ATR14 series
    atr = [0.0] * n
    if n > 15:
        trs = [
            max(bars[i]["h"] - bars[i]["l"], abs(bars[i]["h"] - bars[i - 1]["c"]), abs(bars[i]["l"] - bars[i - 1]["c"]))
            for i in range(1, n)
        ]
        a = sum(trs[:14]) / 14.0
        atr[14] = a
        for i in range(14, len(trs)):
            a = (a * 13.0 + trs[i]) / 14.0
            atr[i + 1] = a

    # MACD(12,26,9) series
    def ema(vals: List[float], p: int) -> List[float]:
        k = 2.0 / (p + 1)
        out = [vals[0]]
        for v in vals[1:]:
            out.append(v * k + out[-1] * (1.0 - k))
        return out

    e12 = ema(closes, 12)
    e26 = ema(closes, 26)
    macd = [a - b for a, b in zip(e12, e26)]
    macd_sig = ema(macd, 9)

    # Prefix sums for O(1) SMA & avg volume
    ps_c = [0.0]
    ps_v = [0.0]
    for c, v in zip(closes, vols):
        ps_c.append(ps_c[-1] + c)
        ps_v.append(ps_v[-1] + v)

    return {"rsi": rsi, "atr": atr, "macd": macd, "macd_sig": macd_sig, "ps_c": ps_c, "ps_v": ps_v}


def _sma_at(ps: List[float], idx: int, period: int) -> Optional[float]:
    if idx + 1 < period:
        return None
    return (ps[idx + 1] - ps[idx + 1 - period]) / period


def simulate_segment(
    bars: List[Dict[str, Any]],
    pre: Dict[str, List[float]],
    start_idx: int,
    end_idx: int,
    params: Dict[str, Any],
) -> Dict[str, Any]:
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

    equity = 1.0
    peak = 1.0
    max_dd = 0.0
    trades = 0
    wins = 0
    trade_rets: List[float] = []

    in_pos = False
    entry = 0.0
    stop = 0.0
    target = 0.0
    high_since_entry = 0.0
    hold_days = 0

    begin = max(start_idx, sma_slow, 200 if use_sma200 else 50)
    for i in range(begin, end_idx):
        b = bars[i]
        if in_pos:
            hold_days += 1
            high_since_entry = max(high_since_entry, b["h"])
            if trail_mult > 0 and atr_s[i] > 0:
                stop = max(stop, high_since_entry - trail_mult * atr_s[i])

            exit_price = None
            if b["l"] <= stop:
                exit_price = stop
            elif b["h"] >= target:
                exit_price = target
            elif max_hold > 0 and hold_days >= max_hold:
                exit_price = b["c"]
            elif i == end_idx - 1:
                exit_price = b["c"]

            if exit_price is not None:
                ret = (exit_price - entry) / entry - ROUND_TRIP_COST
                equity *= 1.0 + ret
                peak = max(peak, equity)
                dd = (peak - equity) / peak
                max_dd = max(max_dd, dd)
                trades += 1
                if ret > 0:
                    wins += 1
                trade_rets.append(ret * 100.0)
                in_pos = False
            continue

        sf = _sma_at(ps_c, i, sma_fast)
        ss = _sma_at(ps_c, i, sma_slow)
        if sf is None or ss is None:
            continue
        c = b["c"]
        if not (c > sf and sf > ss):
            continue
        if use_sma200:
            s200 = _sma_at(ps_c, i, 200)
            if s200 is None or c <= s200:
                continue
        if not (rsi_min <= rsi_s[i] < rsi_max):
            continue
        if use_macd and not (macd_s[i] > macd_sig_s[i]):
            continue
        if min_vol_ratio > 0:
            avg_v = _sma_at(ps_v, i, 20)
            if avg_v is None or avg_v <= 0 or (b["v"] / avg_v) < min_vol_ratio:
                continue
        a = atr_s[i]
        if a <= 0:
            continue

        in_pos = True
        entry = c
        high_since_entry = c
        hold_days = 0
        stop = c - stop_mult * a
        target = c + tp_mult * a

    return {
        "trades": trades,
        "wins": wins,
        "total_return_pct": (equity - 1.0) * 100.0,
        "max_dd_pct": max_dd * 100.0,
        "trade_rets": trade_rets,
    }


def evaluate(cache: Dict[str, List[Dict[str, Any]]], params: Dict[str, Any]) -> Dict[str, Any]:
    is_rets, is_dds, oos_rets, oos_dds = [], [], [], []
    is_trades = is_wins = oos_trades = oos_wins = 0
    is_all_tr, oos_all_tr = [], []

    for sym, bars in cache.items():
        if len(bars) < 300:
            continue
        pre = _precompute(bars)
        split = int(len(bars) * 0.70)
        res_is = simulate_segment(bars, pre, 0, split, params)
        res_oos = simulate_segment(bars, pre, split, len(bars), params)

        is_trades += res_is["trades"]
        is_wins += res_is["wins"]
        is_rets.append(res_is["total_return_pct"])
        is_dds.append(res_is["max_dd_pct"])
        is_all_tr.extend(res_is["trade_rets"])

        oos_trades += res_oos["trades"]
        oos_wins += res_oos["wins"]
        oos_rets.append(res_oos["total_return_pct"])
        oos_dds.append(res_oos["max_dd_pct"])
        oos_all_tr.extend(res_oos["trade_rets"])

    def agg(rets: List[float], dds: List[float], tr: int, w: int, all_tr: List[float]) -> Dict[str, Any]:
        mean_ret = sum(rets) / max(len(rets), 1)
        mean_dd = sum(dds) / max(len(dds), 1)
        win_rate = (w / tr * 100.0) if tr > 0 else 0.0
        avg_tr = sum(all_tr) / max(len(all_tr), 1)
        calmar = mean_ret / max(mean_dd, 1.0)
        return {
            "trades": tr,
            "win_rate_pct": round(win_rate, 2),
            "avg_trade_pct": round(avg_tr, 2),
            "mean_return_pct": round(mean_ret, 2),
            "mean_max_dd_pct": round(mean_dd, 2),
            "calmar": round(calmar, 4),
        }

    is_m = agg(is_rets, is_dds, is_trades, is_wins, is_all_tr)
    oos_m = agg(oos_rets, oos_dds, oos_trades, oos_wins, oos_all_tr)
    composite = round(0.4 * is_m["calmar"] + 0.6 * oos_m["calmar"], 4)

    return {
        "tickers": len(is_rets),
        "in_sample_3_5y": is_m,
        "out_of_sample_1_5y": oos_m,
        "composite_score": composite,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--fetch-cache", action="store_true", help="Fetch and cache 5Y OHLCV data")
    args = parser.parse_args()

    if args.fetch_cache or not CACHE_PATH.exists():
        cache = build_cache()
    else:
        cache = json.loads(CACHE_PATH.read_text(encoding="utf-8"))

    brief = json.loads((PROJECT_ROOT / "config" / "brief.json").read_text(encoding="utf-8"))
    params = dict(brief.get("risk_constraints", {}))
    params.update(brief.get("strategy_params", {}))
    result = evaluate(cache, params)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
