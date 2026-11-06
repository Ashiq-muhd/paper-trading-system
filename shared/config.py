"""
Configuration for the 6-agent paper trading system.
"""
from dataclasses import dataclass, field
from typing import Dict, List, Optional
import os


@dataclass
class ScannerConfig:
    """Scanner agent configuration."""
    min_volume_spike_ratio: float = 3.0  # 3x average volume
    min_price_momentum: float = 0.02  # 2% price change
    scan_interval_seconds: int = 30
    max_pairs_to_scan: int = 50
    min_liquidity_usd: float = 10000
    excluded_tokens: List[str] = field(default_factory=lambda: ["USDT", "USDC", "DAI", "BUSD"])
    data_source: str = "mock"  # "mock", "dexscreener", "birdeye"


@dataclass
class RugCheckerConfig:
    """Rug Checker agent configuration."""
    max_risk_score: float = 0.3  # Reject if risk > 30%
    check_honeypot: bool = True
    check_mintable: bool = True
    check_freezable: bool = True
    check_liquidity_locked: bool = True
    check_ownership_renounced: bool = True
    min_liquidity_lock_days: int = 30
    simulation_mode: bool = True  # Use mock data for demo


@dataclass
class PositionSizerConfig:
    """Position Sizer agent configuration."""
    max_position_pct_of_equity: float = 0.05  # 5% max per position
    risk_per_trade_pct: float = 0.02  # 2% risk per trade
    kelly_fraction: float = 0.25  # Conservative Kelly (25%)
    min_position_usd: float = 1.0  # Lower min for small accounts
    max_position_usd: float = 500.0
    confidence_weight: float = 0.5  # How much confidence affects sizing


@dataclass
class ExecutorConfig:
    """Executor agent configuration."""
    default_slippage_tolerance: float = 0.01  # 1%
    max_slippage_tolerance: float = 0.05  # 5%
    fee_rate: float = 0.003  # 0.3% per trade
    execution_delay_ms: int = 100  # Simulated latency
    partial_fill_probability: float = 0.05
    reject_on_high_slippage: bool = True


@dataclass
class TradeLoggerConfig:
    """Trade Logger agent configuration."""
    log_to_file: bool = True
    log_file_path: str = "data/trades.jsonl"
    log_level: str = "INFO"
    include_reasoning: bool = True


@dataclass
class EquityTrackerConfig:
    """Equity Tracker agent configuration."""
    update_interval_seconds: int = 10
    initial_equity_usd: float = 44.82  # Starting balance from the reel
    benchmark_symbol: str = "SOL"
    calculate_sharpe: bool = True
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
    enable_dashboard: bool = True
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