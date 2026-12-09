"""Worker B (Research): Fetches stock headlines, scores sentiment, and flags risk events."""

import re
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Dict, List

from orchestrator.models import NewsItem, ResearchResult, TickerInfo

USER_AGENT = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"

POSITIVE_KEYWORDS = [
    "beat", "beats", "surge", "record", "upgrade", "growth", "strong",
    "rally", "profit", "buyback", "dividend", "breakthrough", "ai demand",
    "上方修正", "増益", "最高益", "自社株買い", "増配", "好調", "反発",
]

NEGATIVE_KEYWORDS = [
    "miss", "plunge", "downgrade", "lawsuit", "recall", "probe", "fraud",
    "cut", "cuts", "layoff", "decline", "drop", "warning", "slump", "tariff",
    "下方修正", "減益", "赤字", "不祥事", "リコール", "急落", "懸念", "悪化",
]

RISK_FLAG_KEYWORDS = {
    "決算・業績下方修正警戒": ["guidance cut", "profit warning", "miss", "下方修正", "業績悪化"],
    "規制・訴訟・不祥事リスク": ["lawsuit", "probe", "sec", "antitrust", "recall", "不祥事", "リコール"],
    "アナリスト格下げ・急落警戒": ["downgrade", "plunge", "slump", "急落", "格下げ"],
    "AI設備投資(CapEx)削減・減速警戒": [
        "capex cut", "cut capex", "capex slowdown", "ai spending cut",
        "reduce capex", "slash capex", "slowing ai spending", "data center delay",
        "capex削減", "設備投資削減", "ai投資減速", "データセンター延期",
    ],
    "財務・高負債・信用悪化リスク": [
        "debt downgrade", "credit downgrade", "junk status", "liquidity crunch",
        "default risk", "bankruptcy", "insolvency", "credit crunch",
        "債務不履行", "格付け引き下げ", "信用悪化", "資金繰り悪化", "財務悪化",
    ],
}


def _keyword_matches(keyword: str, text_lower: str) -> bool:
    """Match ASCII keywords on word boundaries to avoid false positives (e.g. 'sec' in 'Sector')."""
    if keyword.isascii():
        return re.search(rf"\b{re.escape(keyword)}\b", text_lower) is not None
    return keyword in text_lower


def _fetch_rss(url: str, timeout: int = 12) -> List[Dict[str, str]]:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
    root = ET.fromstring(raw)
    items: List[Dict[str, str]] = []
    for item in root.findall(".//item")[:5]:
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        pub = (item.findtext("pubDate") or "").strip()
        if title:
            items.append({"title": title, "link": link, "published": pub})
    return items


def _fetch_headlines_for_ticker(ticker: TickerInfo, timeout: int = 12) -> List[Dict[str, str]]:
    if ticker.market == "JP":
        query = urllib.parse.quote(f"{ticker.name} 株")
        url = f"https://news.google.com/rss/search?q={query}&hl=ja&gl=JP&ceid=JP:ja"
    else:
        encoded = urllib.parse.quote(ticker.symbol, safe="")
        url = f"https://feeds.finance.yahoo.com/rss/2.0/headline?s={encoded}&region=US&lang=en-US"

    try:
        items = _fetch_rss(url, timeout=timeout)
        if items:
            return items
    except Exception:  # noqa: BLE001
        pass

    # Fallback: Google News English search
    query = urllib.parse.quote(f"{ticker.symbol} {ticker.name} stock")
    fallback_url = f"https://news.google.com/rss/search?q={query}&hl=en-US&gl=US&ceid=US:en"
    return _fetch_rss(fallback_url, timeout=timeout)


class ResearchWorker:
    def research_ticker(self, ticker: TickerInfo, timeout: int = 12) -> ResearchResult:
        try:
            raw_items = _fetch_headlines_for_ticker(ticker, timeout=timeout)
            headlines: List[NewsItem] = []
            score = 0
            risk_flags: List[str] = []

            for raw in raw_items:
                title_lower = raw["title"].lower()
                pos = sum(1 for kw in POSITIVE_KEYWORDS if _keyword_matches(kw, title_lower))
                neg = sum(1 for kw in NEGATIVE_KEYWORDS if _keyword_matches(kw, title_lower))

                if pos > neg:
                    sent = "POSITIVE"
                    score += 20
                elif neg > pos:
                    sent = "NEGATIVE"
                    score -= 25
                else:
                    sent = "NEUTRAL"

                for flag_label, kws in RISK_FLAG_KEYWORDS.items():
                    if any(_keyword_matches(kw, title_lower) for kw in kws) and flag_label not in risk_flags:
                        risk_flags.append(flag_label)

                headlines.append(
                    NewsItem(
                        title=raw["title"],
                        link=raw["link"],
                        published=raw["published"],
                        sentiment=sent,
                    )
                )

            score = max(-100, min(100, score))
            if score >= 20 and not risk_flags:
                label = "BULLISH"
            elif score <= -20 or len(risk_flags) >= 2:
                label = "CAUTIOUS"
            else:
                label = "NEUTRAL"

            summary = (
                f"直近{len(headlines)}件のヘッドラインを解析（センチメント: {label} / スコア: {score:+d}）。"
            )
            if risk_flags:
                summary += f" 警戒フラグ: {', '.join(risk_flags)}"

            return ResearchResult(
                symbol=ticker.symbol,
                name=ticker.name,
                sentiment_label=label,
                sentiment_score=score,
                risk_flags=risk_flags,
                headlines=headlines,
                summary=summary,
            )
        except Exception as exc:  # noqa: BLE001
            return ResearchResult(
                symbol=ticker.symbol,
                name=ticker.name,
                sentiment_label="NEUTRAL",
                sentiment_score=0,
                risk_flags=[],
                headlines=[],
                summary="ニュース取得に失敗したため中立扱い",
                error=str(exc),
            )

    def run(self, tickers: List[TickerInfo], timeout: int = 12) -> List[ResearchResult]:
        results: Dict[str, ResearchResult] = {}
        with ThreadPoolExecutor(max_workers=4) as pool:
            future_map = {
                pool.submit(self.research_ticker, t, timeout): t.symbol
                for t in tickers
            }
            for fut in as_completed(future_map):
                sym = future_map[fut]
                results[sym] = fut.result()
        return [results[t.symbol] for t in tickers]
