"""Worker A (Quant / Implement): Fetches market data, computes indicators, and runs 1Y backtest."""

import json
import math
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from orchestrator.models import BacktestSummary, TechnicalResult, TickerInfo

USER_AGENT = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"


def _fetch_yahoo_daily(symbol: str, timeout: int = 15, range_str: str = "1y") -> List[Dict[str, Any]]:
    encoded = urllib.parse.quote(symbol, safe="")
    url = (
        f"https://query1.finance.yahoo.com/v8/finance/chart/{encoded}"
        f"?range={range_str}&interval=1d&includePrePost=false"
    )
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))

    result = (data.get("chart", {}).get("result") or [None])[0]
    if not result:
        raise ValueError(f"No chart data returned for {symbol}")

    timestamps = result.get("timestamp") or []
    quote = (result.get("indicators", {}).get("quote") or [{}])[0]
    opens = quote.get("open") or []
    highs = quote.get("high") or []
    lows = quote.get("low") or []
    closes = quote.get("close") or []
    volumes = quote.get("volume") or []

    bars: List[Dict[str, Any]] = []
    for i, ts in enumerate(timestamps):
        if i >= len(closes):
            break
        o, h, l, c, v = opens[i], highs[i], lows[i], closes[i], volumes[i]
        if None in (o, h, l, c):
            continue
        bars.append(
            {
                "date": datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d"),
                "open": float(o),
                "high": float(h),
                "low": float(l),
                "close": float(c),
                "volume": float(v or 0),
            }
        )
    return bars


def _sma(values: List[float], period: int) -> Optional[float]:
    if len(values) < period:
        return None
    return sum(values[-period:]) / period


def _ema_series(values: List[float], period: int) -> List[float]:
    if not values:
        return []
    k = 2.0 / (period + 1)
    ema = [values[0]]
    for v in values[1:]:
        ema.append(v * k + ema[-1] * (1.0 - k))
    return ema


def _rsi(closes: List[float], period: int = 14) -> float:
    if len(closes) <= period:
        return 50.0
    gains: List[float] = []
    losses: List[float] = []
    for i in range(1, len(closes)):
        diff = closes[i] - closes[i - 1]
        gains.append(max(diff, 0.0))
        losses.append(max(-diff, 0.0))

    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    for i in range(period, len(gains)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period

    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return 100.0 - (100.0 / (1.0 + rs))


def _macd(closes: List[float]) -> Tuple[float, float]:
    if len(closes) < 35:
        return 0.0, 0.0
    ema12 = _ema_series(closes, 12)
    ema26 = _ema_series(closes, 26)
    macd_line = [a - b for a, b in zip(ema12, ema26)]
    signal_line = _ema_series(macd_line, 9)
    return macd_line[-1], signal_line[-1]


def _atr(bars: List[Dict[str, Any]], period: int = 14) -> float:
    if len(bars) < 2:
        return 0.0
    trs: List[float] = []
    for i in range(1, len(bars)):
        h = bars[i]["high"]
        l = bars[i]["low"]
        prev_c = bars[i - 1]["close"]
        tr = max(h - l, abs(h - prev_c), abs(l - prev_c))
        trs.append(tr)
    if len(trs) < period:
        return sum(trs) / max(len(trs), 1)
    atr = sum(trs[:period]) / period
    for tr in trs[period:]:
        atr = (atr * (period - 1) + tr) / period
    return atr


def _run_swing_backtest(
    bars: List[Dict[str, Any]],
    stop_mult: float,
    tp_mult: float,
    max_rsi: float,
    use_sma200_filter: bool = False,
    max_hold_days: int = 0,
) -> BacktestSummary:
    """Walk-forward daily swing backtest over the last ~1Y trading window (with SMA200 warmup)."""
    min_req = 200 if use_sma200_filter else 60
    if len(bars) < min_req:
        return BacktestSummary(trades=0, win_rate_pct=0.0, total_return_pct=0.0, max_drawdown_pct=0.0)

    equity = 1.0
    peak = 1.0
    max_dd = 0.0
    wins = 0
    trades = 0

    in_pos = False
    entry = 0.0
    stop = 0.0
    target = 0.0
    hold_days = 0

    closes = [b["close"] for b in bars]
    start_bar = max(200 if use_sma200_filter else 50, len(bars) - 252)
    for i in range(start_bar, len(bars)):
        bar = bars[i]
        if in_pos:
            hold_days += 1
            exit_price = None
            if bar["low"] <= stop:
                exit_price = stop
            elif bar["high"] >= target:
                exit_price = target
            elif max_hold_days > 0 and hold_days >= max_hold_days:
                exit_price = bar["close"]
            elif i == len(bars) - 1:
                exit_price = bar["close"]

            if exit_price is not None:
                ret = (exit_price - entry) / entry
                equity *= 1.0 + ret
                peak = max(peak, equity)
                dd = (peak - equity) / peak
                max_dd = max(max_dd, dd)
                trades += 1
                if ret > 0:
                    wins += 1
                in_pos = False
            continue

        window_closes = closes[: i + 1]
        sma20 = sum(window_closes[-20:]) / 20.0
        sma50 = sum(window_closes[-50:]) / 50.0
        rsi14 = _rsi(window_closes[-40:], 14)
        atr14 = _atr(bars[max(0, i - 25) : i + 1], 14)
        c = bar["close"]

        if use_sma200_filter:
            sma200_w = sum(window_closes[-200:]) / 200.0
            if c <= sma200_w:
                continue

        if c > sma20 and sma20 > sma50 and 45.0 <= rsi14 < max_rsi and atr14 > 0:
            in_pos = True
            entry = c
            hold_days = 0
            stop = c - stop_mult * atr14
            target = c + tp_mult * atr14

    win_rate = (wins / trades * 100.0) if trades > 0 else 0.0
    total_ret = (equity - 1.0) * 100.0
    return BacktestSummary(
        trades=trades,
        win_rate_pct=round(win_rate, 1),
        total_return_pct=round(total_ret, 2),
        max_drawdown_pct=round(max_dd * 100.0, 2),
    )


class QuantWorker:
    def analyze_ticker(
        self,
        ticker: TickerInfo,
        risk_constraints: Dict[str, Any],
        timeout: int = 15,
    ) -> TechnicalResult:
        try:
            use_sma200_filter = bool(risk_constraints.get("use_sma200_filter", False))
            max_hold_days = int(risk_constraints.get("max_hold_days", 0))
            bars = _fetch_yahoo_daily(
                ticker.symbol,
                timeout=timeout,
                range_str="2y" if use_sma200_filter else "1y",
            )
            if len(bars) < 55:
                raise ValueError(f"Insufficient history ({len(bars)} bars)")

            closes = [b["close"] for b in bars]
            volumes = [b["volume"] for b in bars]
            latest = bars[-1]
            prev = bars[-2]

            close = latest["close"]
            change_1d_pct = ((close - prev["close"]) / prev["close"]) * 100.0
            sma20 = _sma(closes, 20) or close
            sma50 = _sma(closes, 50) or close
            sma200 = _sma(closes, 200)
            rsi14 = _rsi(closes, 14)
            macd_val, macd_sig = _macd(closes)
            atr14 = _atr(bars, 14)
            avg_vol_20d = sum(volumes[-20:]) / 20.0

            stop_mult = float(risk_constraints.get("stop_loss_atr_multiplier", 2.0))
            tp_mult = float(risk_constraints.get("take_profit_atr_multiplier", 3.5))
            max_rsi = float(risk_constraints.get("avoid_overbought_rsi", 72.0))
            min_rr = float(risk_constraints.get("min_risk_reward_ratio", 1.5))
            min_vol = float(risk_constraints.get("min_avg_volume", 100000))

            score = 50
            reasons: List[str] = []

            if close > sma20 and sma20 > sma50:
                trend = "UPTREND"
                score += 20
                reasons.append("上昇トレンド（終値 > SMA20 > SMA50）")
            elif close < sma20 and sma20 < sma50:
                trend = "DOWNTREND"
                score -= 20
                reasons.append("下降トレンド（終値 < SMA20 < SMA50）")
            else:
                trend = "SIDEWAYS"
                reasons.append("レンジ／トレンド転換局面")

            if sma200 is not None:
                if close > sma200:
                    score += 10
                    reasons.append("長期線（SMA200）を上回る")
                else:
                    score -= 10
                    reasons.append("長期線（SMA200）を下回る")

            if macd_val > macd_sig:
                score += 10
                reasons.append("MACDがシグナル線上（モメンタム良好）")
            else:
                score -= 5
                reasons.append("MACDがシグナル線下")

            if 45.0 <= rsi14 <= 65.0:
                score += 10
                reasons.append(f"RSI14={rsi14:.1f}（過熱感のない健全圏）")
            elif rsi14 >= max_rsi:
                score -= 15
                reasons.append(f"RSI14={rsi14:.1f}（買われすぎ警戒）")
            elif rsi14 < 35.0:
                reasons.append(f"RSI14={rsi14:.1f}（売られすぎ圏）")

            if avg_vol_20d < min_vol:
                score -= 20
                reasons.append(f"出来高不足（20日平均 {avg_vol_20d:,.0f}）")

            score = max(0, min(100, score))

            # Price levels
            entry = round(close, 2)
            stop_loss = round(max(0.01, close - stop_mult * atr14), 2) if atr14 > 0 else None
            take_profit = round(close + tp_mult * atr14, 2) if atr14 > 0 else None
            rr = None
            if stop_loss is not None and take_profit is not None and entry > stop_loss:
                rr = round((take_profit - entry) / (entry - stop_loss), 2)

            backtest = _run_swing_backtest(
                bars,
                stop_mult,
                tp_mult,
                max_rsi,
                use_sma200_filter=use_sma200_filter,
                max_hold_days=max_hold_days,
            )

            # Build last 120 trading days history with rolling SMA20 / SMA50 for charting
            history: List[Dict[str, Any]] = []
            start_idx = max(0, len(bars) - 120)
            for i in range(start_idx, len(bars)):
                s20 = round(sum(closes[i - 19 : i + 1]) / 20.0, 2) if i >= 19 else None
                s50 = round(sum(closes[i - 49 : i + 1]) / 50.0, 2) if i >= 49 else None
                history.append(
                    {
                        "d": bars[i]["date"],
                        "c": round(bars[i]["close"], 2),
                        "s20": s20,
                        "s50": s50,
                    }
                )

            sma200_ok = (not use_sma200_filter) or (sma200 is not None and close > sma200)
            if not sma200_ok:
                reasons.append("長期線（SMA200）以下のためBUY見送り")

            if (
                score >= 70
                and trend == "UPTREND"
                and sma200_ok
                and rsi14 < max_rsi
                and avg_vol_20d >= min_vol
                and rr is not None
                and rr >= min_rr
            ):
                signal = "BUY"
            elif score >= 50:
                signal = "WATCH"
            else:
                signal = "AVOID"

            return TechnicalResult(
                symbol=ticker.symbol,
                name=ticker.name,
                market=ticker.market,
                currency=ticker.currency,
                as_of=latest["date"],
                close=round(close, 2),
                change_1d_pct=round(change_1d_pct, 2),
                sma20=round(sma20, 2),
                sma50=round(sma50, 2),
                sma200=round(sma200, 2) if sma200 is not None else None,
                rsi14=round(rsi14, 1),
                macd=round(macd_val, 3),
                macd_signal=round(macd_sig, 3),
                atr14=round(atr14, 2),
                avg_volume_20d=round(avg_vol_20d, 0),
                trend=trend,
                signal=signal,
                score=score,
                entry_price=entry,
                stop_loss=stop_loss,
                take_profit=take_profit,
                risk_reward=rr,
                reasons=reasons,
                backtest=backtest,
                history=history,
            )
        except Exception as exc:  # noqa: BLE001
            return TechnicalResult(
                symbol=ticker.symbol,
                name=ticker.name,
                market=ticker.market,
                currency=ticker.currency,
                as_of="N/A",
                close=0.0,
                change_1d_pct=0.0,
                sma20=0.0,
                sma50=0.0,
                sma200=None,
                rsi14=50.0,
                macd=0.0,
                macd_signal=0.0,
                atr14=0.0,
                avg_volume_20d=0.0,
                trend="UNKNOWN",
                signal="AVOID",
                score=0,
                error=str(exc),
            )

    def run(
        self,
        tickers: List[TickerInfo],
        risk_constraints: Dict[str, Any],
        timeout: int = 15,
    ) -> List[TechnicalResult]:
        results: Dict[str, TechnicalResult] = {}
        with ThreadPoolExecutor(max_workers=4) as pool:
            future_map = {
                pool.submit(self.analyze_ticker, t, risk_constraints, timeout): t.symbol
                for t in tickers
            }
            for fut in as_completed(future_map):
                sym = future_map[fut]
                results[sym] = fut.result()
        return [results[t.symbol] for t in tickers]
