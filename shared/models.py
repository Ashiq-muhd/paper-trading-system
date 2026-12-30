"""
Shared data models for the 6-agent paper trading system.
"""
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any


def utcnow() -> datetime:
    """Current time as a timezone-aware UTC datetime."""
    return datetime.now(timezone.utc)


class TokenPair(str):
    """Trading pair identifier, e.g., 'SOL/USDC'"""


class SignalType(str, Enum):
    BUY = "buy"
    SELL = "sell"
    HOLD = "hold"


class RiskLevel(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class TradeStatus(str, Enum):
    PENDING = "pending"
    EXECUTED = "executed"
    REJECTED = "rejected"
    CANCELLED = "cancelled"


@dataclass
class TokenInfo:
    """Information about a token pair."""
    pair: TokenPair
    base_token: str
    quote_token: str
    price: float
    volume_24h: float
    price_change_24h: float
    liquidity: float
    market_cap: float | None = None
    created_at: datetime = field(default_factory=utcnow)
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class ScanSignal:
    """Signal emitted by the Scanner agent."""
    pair: TokenPair
    signal_type: SignalType
    confidence: float  # 0.0 - 1.0
    volume_spike_ratio: float
    price_momentum: float
    id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    timestamp: datetime = field(default_factory=utcnow)
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class RugCheckResult:
    """Result from the Rug Checker agent."""
    pair: TokenPair
    is_safe: bool
    risk_level: RiskLevel
    checks: dict[str, bool]  # check name -> True if the token PASSED that check
    risk_score: float  # 0.0 - 1.0 (higher = riskier)
    timestamp: datetime = field(default_factory=utcnow)
    details: dict[str, Any] = field(default_factory=dict)


@dataclass
class PositionSize:
    """Position sizing calculation from Position Sizer agent."""
    pair: TokenPair
    recommended_size_usd: float
    recommended_size_tokens: float
    max_position_pct: float  # % of equity
    kelly_fraction: float
    confidence_adjusted_size: float
    timestamp: datetime = field(default_factory=utcnow)


@dataclass
class TradeOrder:
    """Order to be executed by the Executor agent."""
    pair: TokenPair
    side: SignalType
    size_usd: float
    size_tokens: float
    price: float
    id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    slippage_tolerance: float = 0.01  # 1%
    status: TradeStatus = TradeStatus.PENDING
    created_at: datetime = field(default_factory=utcnow)
    executed_at: datetime | None = None
    executed_price: float | None = None
    fees_usd: float = 0.0
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class TradeRecord:
    """Complete trade record from Trade Logger."""
    order_id: str
    pair: TokenPair
    side: SignalType
    entry_price: float
    id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    exit_price: float | None = None
    size_usd: float = 0.0
    size_tokens: float = 0.0
    pnl_usd: float = 0.0
    pnl_pct: float = 0.0
    fees_usd: float = 0.0
    hold_time_seconds: float = 0.0
    entry_time: datetime = field(default_factory=utcnow)
    exit_time: datetime | None = None
    scanner_signal: ScanSignal | None = None
    rug_check: RugCheckResult | None = None
    position_size: PositionSize | None = None
    reasoning: str = ""
    status: TradeStatus = TradeStatus.EXECUTED


@dataclass
class EquitySnapshot:
    """Equity tracker snapshot."""
    timestamp: datetime = field(default_factory=utcnow)
    total_equity_usd: float = 0.0
    cash_usd: float = 0.0
    positions_value_usd: float = 0.0
    unrealized_pnl_usd: float = 0.0
    realized_pnl_usd: float = 0.0
    total_trades: int = 0
    winning_trades: int = 0
    losing_trades: int = 0
    win_rate: float = 0.0
    drawdown_pct: float = 0.0  # current distance below the equity peak
    max_drawdown_pct: float = 0.0  # worst drawdown seen so far
    sharpe_ratio: float = 0.0


@dataclass
class AgentMessage:
    """Inter-agent communication message."""
    from_agent: str
    to_agent: str
    message_type: str
    payload: dict[str, Any]
    id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    timestamp: datetime = field(default_factory=utcnow)
    correlation_id: str | None = None
