"""
Main entry point for the 6-agent paper trading system.
Orchestrates all agents and provides CLI/dashboard interface.
"""
import asyncio
import logging
import signal

from agents import (
    EquityTrackerAgent,
    ExecutorAgent,
    MessageBus,
    PositionSizerAgent,
    RugCheckerAgent,
    ScannerAgent,
    TradeLoggerAgent,
)
from agents.equity_tracker import profit_factor
from agents.executor import MockExecutor
from agents.rug_checker import MockRugChecker
from agents.scanner import MockDataProvider
from shared.config import DEFAULT_CONFIG, SystemConfig

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-8s | %(name)-20s | %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("trading_system")


class TradingSystem:
    """
    Main trading system orchestrator.
    Initializes and coordinates all 6 agents.
    """

    def __init__(self, config: SystemConfig | None = None):
        self.config = config or DEFAULT_CONFIG
        self.message_bus = MessageBus()
        self._running = False
        self._shutdown_event = asyncio.Event()

        # Agents
        self.scanner: ScannerAgent | None = None
        self.rug_checker: RugCheckerAgent | None = None
        self.position_sizer: PositionSizerAgent | None = None
        self.executor: ExecutorAgent | None = None
        self.trade_logger: TradeLoggerAgent | None = None
        self.equity_tracker: EquityTrackerAgent | None = None

        # Mock providers
        self.data_provider = MockDataProvider(self.config.scanner)
        self.rug_checker_mock = MockRugChecker(self.config.rug_checker)
        self.executor_mock = MockExecutor(self.config.executor, self.data_provider.get_price)

    async def initialize(self) -> None:
        """Initialize all agents."""
        logger.info("=" * 60)
        logger.info("INITIALIZING 6-AGENT PAPER TRADING SYSTEM")
        logger.info("=" * 60)
        logger.info(f"Mode: {self.config.run_mode}")
        logger.info(f"Initial Equity: ${self.config.equity_tracker.initial_equity_usd:.2f}")

        # Create agents
        self.scanner = ScannerAgent(
            self.message_bus,
            self.config.scanner,
            self.data_provider,
        )

        self.rug_checker = RugCheckerAgent(
            self.message_bus,
            self.config.rug_checker,
            self.rug_checker_mock,
        )

        self.position_sizer = PositionSizerAgent(
            self.message_bus,
            self.config.position_sizer,
            equity_provider=self._get_equity,
        )

        self.executor = ExecutorAgent(
            self.message_bus,
            self.config.executor,
            self.executor_mock,
        )

        self.trade_logger = TradeLoggerAgent(
            self.message_bus,
            self.config.trade_logger,
        )

        self.equity_tracker = EquityTrackerAgent(
            self.message_bus,
            self.config.equity_tracker,
            price_provider=self._get_price,
            max_positions=self.config.max_concurrent_positions,
            stop_loss_pct=self.config.stop_loss_pct,
            take_profit_pct=self.config.take_profit_pct,
        )
        self.executor.portfolio = self.equity_tracker

        # Initialize all agents
        await self.scanner.initialize()
        await self.rug_checker.initialize()
        await self.position_sizer.initialize()
        await self.executor.initialize()
        await self.trade_logger.initialize()
        await self.equity_tracker.initialize()

        # Mark the orchestrator as running before starting its background tasks.
        # run_cli() uses this flag to keep the interactive process alive.
        self._running = True

        # Set running flags for agents that need background tasks.
        self.scanner._running = True
        self.equity_tracker._running = True

        # Start background tasks
        await self.scanner.start_scanning()
        await self.equity_tracker.start_updates()

        logger.info("All agents initialized and started")
        logger.info("=" * 60)

    def _get_equity(self) -> float:
        """Get current equity for position sizer."""
        # This is a synchronous call, so we need to get it from equity tracker state
        # In a real system, this would be more sophisticated
        if self.equity_tracker and self.equity_tracker._equity_history:
            return self.equity_tracker._equity_history[-1].total_equity_usd
        return self.config.equity_tracker.initial_equity_usd

    async def _get_price(self, pair: str) -> float:
        """Get current price for equity tracker."""
        return await self.executor_mock.get_current_price(pair)

    async def start(self) -> None:
        """Start the trading system."""
        if self._running:
            return

        self._running = True
        logger.info("Trading system started")

        # Wait for shutdown signal
        await self._shutdown_event.wait()

    async def stop(self) -> None:
        """Stop the trading system."""
        if not self._running:
            return

        logger.info("Stopping trading system...")
        self._running = False

        # Stop agents
        if self.scanner:
            await self.scanner.stop_scanning()
        if self.equity_tracker:
            await self.equity_tracker.stop_updates()

        # Shutdown all agents
        for agent in [self.scanner, self.rug_checker, self.position_sizer,
                      self.executor, self.trade_logger, self.equity_tracker]:
            if agent:
                await agent.shutdown()

        self._shutdown_event.set()
        logger.info("Trading system stopped")

    async def get_status(self) -> dict:
        """Get system status."""
        equity = await self._get_current_equity()

        return {
            "running": self._running,
            "mode": self.config.run_mode,
            "agents": {
                "scanner": self.scanner.get_metrics() if self.scanner else None,
                "rug_checker": self.rug_checker.get_metrics() if self.rug_checker else None,
                "position_sizer": self.position_sizer.get_metrics() if self.position_sizer else None,
                "executor": self.executor.get_metrics() if self.executor else None,
                "trade_logger": self.trade_logger.get_metrics() if self.trade_logger else None,
                "equity_tracker": self.equity_tracker.get_metrics() if self.equity_tracker else None,
            },
            "equity": equity,
        }

    async def _get_current_equity(self) -> dict:
        """Get current equity snapshot."""
        if not self.equity_tracker:
            return {}

        # Request equity from tracker
        # For now, return latest snapshot
        if self.equity_tracker._equity_history:
            latest = self.equity_tracker._equity_history[-1]
            completed = [t for t in self.equity_tracker._trade_history if t.exit_time]
            return {
                "initial_equity_usd": self.config.equity_tracker.initial_equity_usd,
                "profit_factor": profit_factor(completed),
                "avg_hold_time_seconds": (
                    sum(t.hold_time_seconds for t in completed) / len(completed) if completed else 0
                ),
                "total_equity_usd": latest.total_equity_usd,
                "cash_usd": latest.cash_usd,
                "positions_value_usd": latest.positions_value_usd,
                "unrealized_pnl_usd": latest.unrealized_pnl_usd,
                "realized_pnl_usd": latest.realized_pnl_usd,
                "total_return_pct": (
                    (latest.total_equity_usd - self.config.equity_tracker.initial_equity_usd)
                    / self.config.equity_tracker.initial_equity_usd * 100
                ),
                "max_drawdown_pct": latest.max_drawdown_pct,
                "sharpe_ratio": latest.sharpe_ratio,
                "win_rate_pct": latest.win_rate,
                "total_trades": latest.total_trades,
                "open_positions": len(self.equity_tracker._positions),
            }
        return {}

    def print_status(self) -> None:
        """Print current status to console."""
        if not self.equity_tracker or not self.equity_tracker._equity_history:
            print("System not yet initialized")
            return

        latest = self.equity_tracker._equity_history[-1]
        initial = self.config.equity_tracker.initial_equity_usd

        print("\n" + "=" * 60)
        print("PAPER TRADING SYSTEM STATUS")
        print("=" * 60)
        print(f"Total Equity:     ${latest.total_equity_usd:>10.2f}")
        print(f"Initial Equity:   ${initial:>10.2f}")
        print(f"Total Return:     {((latest.total_equity_usd - initial) / initial * 100):>+10.2f}%")
        print(f"Cash:             ${latest.cash_usd:>10.2f}")
        print(f"Positions Value:  ${latest.positions_value_usd:>10.2f}")
        print(f"Unrealized P&L:   ${latest.unrealized_pnl_usd:>+10.2f}")
        print(f"Realized P&L:     ${latest.realized_pnl_usd:>+10.2f}")
        print(f"Max Drawdown:     {latest.max_drawdown_pct:>10.2f}%")
        print(f"Sharpe Ratio:     {latest.sharpe_ratio:>10.2f}")
        print(f"Win Rate:         {latest.win_rate:>10.2f}%")
        print(f"Total Trades:     {latest.total_trades:>10d}")
        print(f"Open Positions:   {len(self.equity_tracker._positions):>10d}")
        print("=" * 60)


async def run_cli(system: TradingSystem) -> None:
    """Run interactive CLI."""
    print("\n6-Agent Paper Trading System")
    print("Commands: status, trades, positions, performance, quit")
    print("-" * 40)

    while system._running:
        try:
            cmd = await asyncio.get_event_loop().run_in_executor(None, input, "\n> ")
            cmd = cmd.strip().lower()

            if cmd in ("quit", "exit", "q"):
                break
            elif cmd in ("status", "s"):
                system.print_status()
            elif cmd in ("trades", "t"):
                await print_trades(system)
            elif cmd in ("positions", "p"):
                await print_positions(system)
            elif cmd in ("performance", "perf"):
                await print_performance(system)
            elif cmd in ("help", "h", "?"):
                print("Commands: status, trades, positions, performance, quit")
            else:
                print(f"Unknown command: {cmd}")

        except (EOFError, KeyboardInterrupt):
            break
        except Exception as e:
            print(f"Error: {e}")

    await system.stop()


async def print_trades(system: TradingSystem) -> None:
    """Print recent trades."""
    if not system.trade_logger:
        return

    # Request trades from logger
    # For now, access directly
    trades = system.trade_logger._trades[-20:]  # Last 20

    print("\nRECENT TRADES")
    print("-" * 80)
    print(f"{'Pair':<12} {'Side':<6} {'Entry':>12} {'Exit':>12} {'P&L $':>10} {'P&L %':>8} {'Time':>8}")
    print("-" * 80)

    for trade in trades:
        if trade.exit_time:
            hold_min = trade.hold_time_seconds / 60
            print(f"{trade.pair:<12} {trade.side.value:<6} "
                  f"${trade.entry_price:>11.6f} ${trade.exit_price:>11.6f} "
                  f"${trade.pnl_usd:>+9.2f} {trade.pnl_pct:>+7.2f}% {hold_min:>7.1f}m")


async def print_positions(system: TradingSystem) -> None:
    """Print open positions."""
    if not system.equity_tracker:
        return

    positions = system.equity_tracker._positions

    print("\nOPEN POSITIONS")
    print("-" * 80)
    print(f"{'Pair':<12} {'Side':<6} {'Size $':>10} {'Tokens':>15} {'Entry':>12} {'Current':>12} {'Unreal P&L':>12}")
    print("-" * 80)

    for pair, pos in positions.items():
        current_price = await system._get_price(pair)
        if current_price:
            current_value = pos["size_tokens"] * current_price
            unrealized = current_value - pos["size_usd"]
            print(f"{pair:<12} {pos['side']:<6} ${pos['size_usd']:>9.2f} "
                  f"{pos['size_tokens']:>15.4f} ${pos['entry_price']:>11.6f} "
                  f"${current_price:>11.6f} ${unrealized:>+11.2f}")


async def print_performance(system: TradingSystem) -> None:
    """Print performance metrics."""
    if not system.equity_tracker or not system.equity_tracker._trade_history:
        print("No trades yet")
        return

    completed = [t for t in system.equity_tracker._trade_history if t.exit_time is not None]
    if not completed:
        print("No completed trades")
        return

    winning = [t for t in completed if t.pnl_usd > 0]
    losing = [t for t in completed if t.pnl_usd <= 0]

    print("\nPERFORMANCE METRICS")
    print("-" * 40)
    print(f"Total Trades:     {len(completed)}")
    print(f"Winning Trades:   {len(winning)}")
    print(f"Losing Trades:    {len(losing)}")
    print(f"Win Rate:         {len(winning)/len(completed)*100:.1f}%")

    if winning:
        avg_win = sum(t.pnl_usd for t in winning) / len(winning)
        print(f"Avg Win:          ${avg_win:.2f}")
    if losing:
        avg_loss = sum(t.pnl_usd for t in losing) / len(losing)
        print(f"Avg Loss:         ${avg_loss:.2f}")

    total_pnl = sum(t.pnl_usd for t in completed)
    print(f"Total P&L:        ${total_pnl:.2f}")

    if system.equity_tracker._equity_history:
        latest = system.equity_tracker._equity_history[-1]
        print(f"Max Drawdown:     {latest.max_drawdown_pct:.2f}%")
        print(f"Sharpe Ratio:     {latest.sharpe_ratio:.2f}")


async def main():
    """Main entry point."""
    # Create system
    config = SystemConfig.from_env()
    system = TradingSystem(config)

    # Setup signal handlers
    loop = asyncio.get_event_loop()

    def signal_handler():
        logger.info("Shutdown signal received")
        asyncio.create_task(system.stop())

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, signal_handler)
        except NotImplementedError:
            # Windows doesn't support add_signal_handler
            pass

    try:
        # Initialize
        await system.initialize()

        # Run CLI
        await run_cli(system)

    except Exception as e:
        logger.error(f"System error: {e}", exc_info=True)
    finally:
        if system._running:
            await system.stop()

    logger.info("System shutdown complete")


if __name__ == "__main__":
    asyncio.run(main())
