"""
Shared data models for the 6-agent paper trading system.
"""
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Optional, Dict, Any, List
import uuid


class TokenPair(str):
    """Trading pair identifier, e.g., 'SOL/USDC'"""
    pass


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
    market_cap: Optional[float] = None
    created_at: datetime = field(default_factory=datetime.utcnow)
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class ScanSignal:
    """Signal emitted by the Scanner agent."""
    pair: TokenPair
    signal_type: SignalType
    confidence: float  # 0.0 - 1.0
    volume_spike_ratio: float
    price_momentum: float
    id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    timestamp: datetime = field(default_factory=datetime.utcnow)
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class RugCheckResult:
    """Result from the Rug Checker agent."""
    pair: TokenPair
    is_safe: bool
    risk_level: RiskLevel
    checks: Dict[str, bool]  # e.g., {'honeypot': False, 'mintable': True, ...}
    risk_score: float  # 0.0 - 1.0 (higher = riskier)
    timestamp: datetime = field(default_factory=datetime.utcnow)
    details: Dict[str, Any] = field(default_factory=dict)


@dataclass
class PositionSize:
    """Position sizing calculation from Position Sizer agent."""
    pair: TokenPair
    recommended_size_usd: float
    recommended_size_tokens: float
    max_position_pct: float  # % of equity
    risk_per_trade_pct: float
    kelly_fraction: float
    confidence_adjusted_size: float
    timestamp: datetime = field(default_factory=datetime.utcnow)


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
    created_at: datetime = field(default_factory=datetime.utcnow)
    executed_at: Optional[datetime] = None
    executed_price: Optional[float] = None
    fees_usd: float = 0.0
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class TradeRecord:
    """Complete trade record from Trade Logger."""
    order_id: str
    pair: TokenPair
    side: SignalType
    entry_price: float
    id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    exit_price: Optional[float] = None
    size_usd: float = 0.0
    size_tokens: float = 0.0
    pnl_usd: float = 0.0
    pnl_pct: float = 0.0
    fees_usd: float = 0.0
    hold_time_seconds: float = 0.0
    entry_time: datetime = field(default_factory=datetime.utcnow)
    exit_time: Optional[datetime] = None
    scanner_signal: Optional[ScanSignal] = None
    rug_check: Optional[RugCheckResult] = None
    position_size: Optional[PositionSize] = None
    reasoning: str = ""
    status: TradeStatus = TradeStatus.EXECUTED


@dataclass
class EquitySnapshot:
    """Equity tracker snapshot."""
    timestamp: datetime = field(default_factory=datetime.utcnow)
    total_equity_usd: float = 0.0
    cash_usd: float = 0.0
    positions_value_usd: float = 0.0
    unrealized_pnl_usd: float = 0.0
    realized_pnl_usd: float = 0.0
    total_trades: int = 0
    winning_trades: int = 0
    losing_trades: int = 0
    win_rate: float = 0.0
    max_drawdown_pct: float = 0.0
    sharpe_ratio: float = 0.0


@dataclass
class AgentMessage:
    """Inter-agent communication message."""
    from_agent: str
    to_agent: str
    message_type: str
    payload: Dict[str, Any]
    id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    timestamp: datetime = field(default_factory=datetime.utcnow)
    correlation_id: Optional[str] = None