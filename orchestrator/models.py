"""Data models for the 5-Agent Stock Analysis & Paper Trading Team."""

from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional


@dataclass
class TickerInfo:
    symbol: str
    name: str
    market: str
    currency: str
    theme: str = "QUALITY_VALUE"


@dataclass
class MacroSnapshot:
    us10y_yield: Optional[float] = None
    us10y_date: str = "N/A"
    us10y_status: str = "OK"  # "OK", "WARN", "DANGER", "N/A"
    wti_oil: Optional[float] = None
    wti_date: str = "N/A"
    wti_status: str = "OK"  # "OK", "WARN", "DANGER", "N/A"
    capex_cut_symbols: List[str] = field(default_factory=list)
    capex_cut_status: str = "OK"  # "OK", "WARN"
    warning_active: bool = False
    danger_active: bool = False
    alerts: List[str] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class ExecutionPlan:
    run_id: str
    iteration: int
    created_at: str
    tickers: List[TickerInfo]
    risk_constraints: Dict[str, Any]
    verification_criteria: List[str]
    worker_assignments: Dict[str, Any]
    replan_notes: Optional[str] = None
    exclude_buy_symbols: List[str] = field(default_factory=list)
    outlook_2027: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class BacktestSummary:
    trades: int
    win_rate_pct: float
    total_return_pct: float
    max_drawdown_pct: float


@dataclass
class TechnicalResult:
    symbol: str
    name: str
    market: str
    currency: str
    as_of: str
    close: float
    change_1d_pct: float
    sma20: float
    sma50: float
    sma200: Optional[float]
    rsi14: float
    macd: float
    macd_signal: float
    atr14: float
    avg_volume_20d: float
    trend: str
    signal: str  # "BUY", "WATCH", "AVOID"
    score: int  # 0-100
    entry_price: Optional[float] = None
    stop_loss: Optional[float] = None
    take_profit: Optional[float] = None
    risk_reward: Optional[float] = None
    reasons: List[str] = field(default_factory=list)
    backtest: Optional[BacktestSummary] = None
    history: List[Dict[str, Any]] = field(default_factory=list)
    error: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class NewsItem:
    title: str
    link: str
    published: str
    sentiment: str  # "POSITIVE", "NEUTRAL", "NEGATIVE"


@dataclass
class ResearchResult:
    symbol: str
    name: str
    sentiment_label: str  # "BULLISH", "NEUTRAL", "CAUTIOUS"
    sentiment_score: int  # -100 to +100
    risk_flags: List[str] = field(default_factory=list)
    headlines: List[NewsItem] = field(default_factory=list)
    summary: str = ""
    error: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class IntegratedSignal:
    symbol: str
    name: str
    market: str
    currency: str
    as_of: str
    action: str  # "BUY", "WATCH", "AVOID"
    confidence_score: int
    close: float
    change_1d_pct: float
    entry_price: Optional[float]
    stop_loss: Optional[float]
    take_profit: Optional[float]
    risk_reward: Optional[float]
    position_size_pct: float
    technical_reasons: List[str]
    news_sentiment: str
    risk_flags: List[str]
    backtest: Optional[Dict[str, Any]]
    top_headlines: List[Dict[str, Any]]
    rsi14: float = 50.0
    trend: str = "UNKNOWN"
    history: List[Dict[str, Any]] = field(default_factory=list)
    theme: str = "QUALITY_VALUE"
    theme_label: str = ""
    theme_short_label: str = ""
    defensive: bool = False
    crowded_group: Optional[str] = None
    core_2027: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class VerificationCheck:
    name: str
    passed: bool
    detail: str


@dataclass
class VerificationReport:
    approved: bool
    iteration: int
    checks: List[VerificationCheck]
    rework_instructions: List[str] = field(default_factory=list)
    rejected_symbols: List[str] = field(default_factory=list)
    skeptic_notes: List[str] = field(default_factory=list)
    summary: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)
