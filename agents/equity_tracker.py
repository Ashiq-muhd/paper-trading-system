"""
Equity Tracker Agent - Updates balance after every closed trade.
"""
import asyncio
import inspect
import statistics
import time
from typing import Any

from agents.base import BaseAgent
from shared.config import DEFAULT_CONFIG, EquityTrackerConfig
from shared.models import (
    AgentMessage,
    EquitySnapshot,
    TradeOrder,
    TradeRecord,
    TradeStatus,
    utcnow,
)


def profit_factor(completed: list[TradeRecord]) -> float | None:
    """Gross profit divided by gross loss, or None when there are no losses yet."""
    gross_profit = sum(t.pnl_usd for t in completed if t.pnl_usd > 0)
    gross_loss = -sum(t.pnl_usd for t in completed if t.pnl_usd < 0)
    return gross_profit / gross_loss if gross_loss else None


class EquityTrackerAgent(BaseAgent):
    """
    Equity Tracker Agent - Tracks portfolio equity, P&L, and performance metrics.
    Maintains real-time equity snapshots and calculates risk metrics.
    """

    def __init__(
        self,
        message_bus,
        config: EquityTrackerConfig | None = None,
        price_provider: callable | None = None,
        max_positions: int = DEFAULT_CONFIG.max_concurrent_positions,
        stop_loss_pct: float = DEFAULT_CONFIG.stop_loss_pct,
        take_profit_pct: float = DEFAULT_CONFIG.take_profit_pct,
    ):
        super().__init__("equity_tracker", message_bus, config or DEFAULT_CONFIG.equity_tracker)
        self.price_provider = price_provider  # async callable(pair) -> current_price
        self.max_positions = max_positions
        self.stop_loss_pct = stop_loss_pct
        self.take_profit_pct = take_profit_pct

        # State
        self._initial_equity = self.config.initial_equity_usd
        self._cash_usd = self._initial_equity
        self._positions: dict[str, dict[str, Any]] = {}  # pair -> {size_tokens, entry_price, side, size_usd}
        self._equity_history: list[EquitySnapshot] = []
        self._trade_history: list[TradeRecord] = []
        self._update_task: asyncio.Task | None = None
        self._peak_equity = self._initial_equity
        self._max_drawdown_pct = 0.0

    def get_position(self, pair: str) -> dict[str, Any] | None:
        """Return the open position for a pair, if any."""
        return self._positions.get(pair)

    def entry_blocker(self, pair: str, cost_usd: float) -> str | None:
        """Return why a new position cannot be opened, or None if it can."""
        if pair in self._positions:
            return "position already open"
        if len(self._positions) >= self.max_positions:
            return f"max {self.max_positions} positions open"
        if cost_usd > self._cash_usd:
            return "insufficient cash"
        return None

    async def check_exits(self) -> None:
        """Ask the executor to close positions that hit stop-loss or take-profit."""
        for pair, pos in list(self._positions.items()):
            price = await self._get_current_price(pair)
            if not price:
                continue
            change = price / pos["entry_price"] - 1
            if change <= -self.stop_loss_pct:
                reason = "stop loss"
            elif change >= self.take_profit_pct:
                reason = "take profit"
            else:
                continue
            await self.send_message("executor", "exit_signal", {"pair": pair, "reason": reason})

    async def initialize(self) -> None:
        """Initialize equity tracker."""
        self.logger.info("Equity Tracker agent initialized")
        self.logger.info(f"Initial equity: ${self._initial_equity:.2f}")

        # Record initial snapshot
        await self._record_snapshot()

    async def process_message(self, message: AgentMessage) -> None:
        """Process incoming messages."""
        start_time = time.time()

        try:
            # First check for registered handlers (base class mechanism)
            if message.message_type in self._handlers:
                handler = self._handlers[message.message_type]
                if inspect.iscoroutinefunction(handler):
                    await handler(message)
                else:
                    handler(message)

            # Then check for built-in message types
            if message.message_type == "trade_executed":
                await self._handle_trade_executed(message)
            elif message.message_type == "trade_logged":
                await self._handle_trade_logged(message)
            elif message.message_type == "get_equity":
                await self._handle_get_equity(message)
            elif message.message_type == "get_equity_history":
                await self._handle_get_equity_history(message)
            elif message.message_type == "get_performance":
                await self._handle_get_performance(message)

        except Exception as e:
            self.logger.error(f"Error processing message: {e}")
            self._record_error()
        finally:
            self._record_activity((time.time() - start_time) * 1000)

    async def _handle_trade_executed(self, message: AgentMessage) -> None:
        """Handle executed trade from executor."""
        order_data = message.payload.get("order")
        if not order_data:
            return

        order = TradeOrder(**order_data)

        if order.status != TradeStatus.EXECUTED:
            return

        pair = str(order.pair)

        if order.side.value == "buy":
            # Open or add to position
            cost = order.size_usd + order.fees_usd
            if self._cash_usd >= cost:
                self._cash_usd -= cost

                if pair in self._positions:
                    # Add to existing position (average down/up)
                    pos = self._positions[pair]
                    total_tokens = pos["size_tokens"] + order.size_tokens
                    total_cost = pos["size_usd"] + order.size_usd
                    pos["size_tokens"] = total_tokens
                    pos["size_usd"] = total_cost
                    pos["entry_price"] = total_cost / total_tokens if total_tokens > 0 else 0
                else:
                    # New position
                    self._positions[pair] = {
                        "size_tokens": order.size_tokens,
                        "size_usd": order.size_usd,
                        "entry_price": order.executed_price,
                        "side": "long",
                    }

                self.logger.debug(f"Opened position: {pair} ${order.size_usd:.2f}")

        else:  # SELL
            # Close or reduce position
            if pair in self._positions:
                pos = self._positions[pair]
                # Calculate proceeds
                proceeds = order.size_usd - order.fees_usd
                self._cash_usd += proceeds

                # Reduce position
                pos["size_tokens"] -= order.size_tokens
                pos["size_usd"] -= order.size_usd

                if pos["size_tokens"] <= 0.000001:
                    # Position closed
                    del self._positions[pair]
                    self.logger.debug(f"Closed position: {pair}")

        # Record snapshot after trade
        await self._record_snapshot()

    async def _handle_trade_logged(self, message: AgentMessage) -> None:
        """Handle logged trade from trade logger."""
        trade_data = message.payload.get("trade")
        if trade_data:
            trade = TradeRecord(**trade_data)
            self._trade_history.append(trade)

    async def _record_snapshot(self) -> None:
        """Record current equity snapshot."""
        # Calculate positions value
        positions_value = 0.0
        unrealized_pnl = 0.0

        for pair, pos in list(self._positions.items()):
            current_price = await self._get_current_price(pair)
            if current_price:
                position_value = pos["size_tokens"] * current_price
                positions_value += position_value
                # Unrealized P&L
                entry_value = pos["size_tokens"] * pos["entry_price"]
                unrealized_pnl += position_value - entry_value

        total_equity = self._cash_usd + positions_value

        # Update peak equity
        self._peak_equity = max(self._peak_equity, total_equity)

        # Calculate drawdown
        drawdown_pct = ((self._peak_equity - total_equity) / self._peak_equity) * 100 if self._peak_equity > 0 else 0
        self._max_drawdown_pct = max(self._max_drawdown_pct, drawdown_pct)

        # Calculate realized P&L from completed trades
        realized_pnl = sum(t.pnl_usd for t in self._trade_history if t.exit_time is not None)

        # Calculate win rate
        completed_trades = [t for t in self._trade_history if t.exit_time is not None]
        winning_trades = [t for t in completed_trades if t.pnl_usd > 0]
        win_rate = len(winning_trades) / len(completed_trades) * 100 if completed_trades else 0

        # Calculate Sharpe ratio (simplified)
        sharpe = self._calculate_sharpe()

        snapshot = EquitySnapshot(
            timestamp=utcnow(),
            total_equity_usd=total_equity,
            cash_usd=self._cash_usd,
            positions_value_usd=positions_value,
            unrealized_pnl_usd=unrealized_pnl,
            realized_pnl_usd=realized_pnl,
            total_trades=len(completed_trades),
            winning_trades=len(winning_trades),
            losing_trades=len(completed_trades) - len(winning_trades),
            win_rate=win_rate,
            drawdown_pct=drawdown_pct,
            max_drawdown_pct=self._max_drawdown_pct,
            sharpe_ratio=sharpe,
        )

        self._equity_history.append(snapshot)

        # Keep history limited
        if len(self._equity_history) > 10000:
            self._equity_history = self._equity_history[-5000:]

    def _calculate_sharpe(self) -> float:
        """Calculate Sharpe ratio from equity history."""
        if len(self._equity_history) < 30:
            return 0.0

        # Calculate returns from equity snapshots
        returns = []
        for i in range(1, len(self._equity_history)):
            prev = self._equity_history[i-1].total_equity_usd
            curr = self._equity_history[i].total_equity_usd
            if prev > 0:
                returns.append((curr - prev) / prev)

        if len(returns) < 2:
            return 0.0

        mean_return = statistics.mean(returns)
        std_return = statistics.stdev(returns) if len(returns) > 1 else 0

        if std_return == 0:
            return 0.0

        # Annualize. Approximate: trades add snapshots between the regular ones.
        periods_per_year = 365 * 24 * 3600 / self.config.update_interval_seconds
        sharpe = (mean_return * periods_per_year - self.config.risk_free_rate) / (std_return * (periods_per_year ** 0.5))

        return sharpe

    async def _get_current_price(self, pair: str) -> float | None:
        """Get current price for a pair."""
        if self.price_provider:
            try:
                return await self.price_provider(pair)
            except Exception as e:
                self.logger.warning(f"Error getting price for {pair}: {e}")

        return None

    async def _handle_get_equity(self, message: AgentMessage) -> None:
        """Handle request for current equity."""
        # Calculate current positions value
        positions_value = 0.0
        for pair, pos in list(self._positions.items()):
            price = await self._get_current_price(pair)
            if price:
                positions_value += pos["size_tokens"] * price

        total_equity = self._cash_usd + positions_value

        await self.send_message(
            to_agent=message.from_agent,
            message_type="equity_response",
            payload={
                "total_equity_usd": total_equity,
                "cash_usd": self._cash_usd,
                "positions_value_usd": positions_value,
                "unrealized_pnl_usd": positions_value - sum(p["size_usd"] for p in self._positions.values()),
                "initial_equity_usd": self._initial_equity,
                "total_return_pct": ((total_equity - self._initial_equity) / self._initial_equity) * 100,
                "open_positions": len(self._positions),
            },
            correlation_id=message.correlation_id,
        )

    async def _handle_get_equity_history(self, message: AgentMessage) -> None:
        """Handle request for equity history."""
        limit = message.payload.get("limit", 500)
        history = self._equity_history[-limit:]

        await self.send_message(
            to_agent=message.from_agent,
            message_type="equity_history_response",
            payload={
                "history": [
                    {
                        "timestamp": s.timestamp.isoformat(),
                        "total_equity_usd": s.total_equity_usd,
                        "cash_usd": s.cash_usd,
                        "positions_value_usd": s.positions_value_usd,
                        "unrealized_pnl_usd": s.unrealized_pnl_usd,
                        "realized_pnl_usd": s.realized_pnl_usd,
                        "drawdown_pct": s.drawdown_pct,
                    }
                    for s in history
                ]
            },
            correlation_id=message.correlation_id,
        )

    async def _handle_get_performance(self, message: AgentMessage) -> None:
        """Handle request for performance metrics."""
        if not self._equity_history:
            return

        latest = self._equity_history[-1]
        initial = self._equity_history[0].total_equity_usd if self._equity_history else self._initial_equity

        total_return = ((latest.total_equity_usd - initial) / initial) * 100

        # Calculate additional metrics
        completed = [t for t in self._trade_history if t.exit_time is not None]
        avg_win = statistics.mean([t.pnl_usd for t in completed if t.pnl_usd > 0]) if any(t.pnl_usd > 0 for t in completed) else 0
        avg_loss = statistics.mean([t.pnl_usd for t in completed if t.pnl_usd <= 0]) if any(t.pnl_usd <= 0 for t in completed) else 0

        await self.send_message(
            to_agent=message.from_agent,
            message_type="performance_response",
            payload={
                "total_equity_usd": latest.total_equity_usd,
                "initial_equity_usd": initial,
                "total_return_pct": total_return,
                "total_return_usd": latest.total_equity_usd - initial,
                "max_drawdown_pct": latest.max_drawdown_pct,
                "sharpe_ratio": latest.sharpe_ratio,
                "win_rate_pct": latest.win_rate,
                "total_trades": latest.total_trades,
                "winning_trades": latest.winning_trades,
                "losing_trades": latest.losing_trades,
                "avg_win_usd": avg_win,
                "avg_loss_usd": avg_loss,
                "profit_factor": profit_factor(completed),
                "realized_pnl_usd": latest.realized_pnl_usd,
                "unrealized_pnl_usd": latest.unrealized_pnl_usd,
                "open_positions": len(self._positions),
            },
            correlation_id=message.correlation_id,
        )

    async def start_updates(self) -> None:
        """Start periodic equity updates."""
        if self._update_task:
            return

        async def update_loop():
            while self._running:
                await self.check_exits()
                await self._record_snapshot()
                await asyncio.sleep(self.config.update_interval_seconds)

        self._update_task = asyncio.create_task(update_loop())
        self.logger.info(f"Started equity updates every {self.config.update_interval_seconds}s")

    async def stop_updates(self) -> None:
        """Stop periodic equity updates."""
        if self._update_task:
            self._update_task.cancel()
            try:
                await self._update_task
            except asyncio.CancelledError:
                pass
            self._update_task = None

    async def shutdown(self) -> None:
        """Shutdown equity tracker."""
        await self.stop_updates()
        self.logger.info(f"Equity Tracker shutdown. Cash: ${self._cash_usd:.2f}, "
                         f"open positions: {len(self._positions)}")
