"""
Configuration for the 6-agent paper trading system.
"""
import os
from dataclasses import dataclass, field


@dataclass
class ScannerConfig:
    """Scanner agent configuration."""
    min_volume_spike_ratio: float = 3.0  # 3x average volume
    min_price_momentum: float = 0.02  # 2% price change
    scan_interval_seconds: int = 30
    min_liquidity_usd: float = 10000


@dataclass
class RugCheckerConfig:
    """Rug Checker agent configuration."""
    max_risk_score: float = 0.3  # Reject if risk > 30%


@dataclass
class PositionSizerConfig:
    """Position Sizer agent configuration."""
    max_position_pct_of_equity: float = 0.05  # 5% max per position
    kelly_fraction: float = 0.25  # Conservative Kelly (25%)
    min_position_usd: float = 1.0  # Lower min for small accounts
    max_position_usd: float = 500.0


@dataclass
class ExecutorConfig:
    """Executor agent configuration."""
    base_slippage: float = 0.01  # 1% typical slippage, scaled by order size and noise
    max_slippage_tolerance: float = 0.05  # Reject entries that would slip more than this
    fee_rate: float = 0.003  # 0.3% per trade
    execution_delay_ms: int = 100  # Simulated latency
    partial_fill_probability: float = 0.05  # Entries only; exits always fill in full


@dataclass
class TradeLoggerConfig:
    """Trade Logger agent configuration."""
    log_to_file: bool = True
    log_file_path: str = "data/trades.jsonl"


@dataclass
class EquityTrackerConfig:
    """Equity Tracker agent configuration."""
    update_interval_seconds: int = 10
    initial_equity_usd: float = 44.82  # Starting simulated balance
    risk_free_rate: float = 0.02  # 2% annual


@dataclass
class SystemConfig:
    """Main system configuration."""
    scanner: ScannerConfig = field(default_factory=ScannerConfig)
    rug_checker: RugCheckerConfig = field(default_factory=RugCheckerConfig)
    position_sizer: PositionSizerConfig = field(default_factory=PositionSizerConfig)
    executor: ExecutorConfig = field(default_factory=ExecutorConfig)
    trade_logger: TradeLoggerConfig = field(default_factory=TradeLoggerConfig)
    equity_tracker: EquityTrackerConfig = field(default_factory=EquityTrackerConfig)

    # System-wide
    run_mode: str = "paper"  # Informational mode label; execution remains simulated.
    max_concurrent_positions: int = 10
    stop_loss_pct: float = 0.10  # 10% stop loss
    take_profit_pct: float = 0.20  # 20% take profit
    dashboard_port: int = 8080

    @classmethod
    def from_env(cls) -> "SystemConfig":
        """Load configuration from environment variables."""
        return cls(
            equity_tracker=EquityTrackerConfig(
                initial_equity_usd=float(os.getenv("INITIAL_EQUITY", "44.82"))
            ),
            run_mode=os.getenv("RUN_MODE", "paper"),
        )


# Default configuration instance
DEFAULT_CONFIG = SystemConfig()
