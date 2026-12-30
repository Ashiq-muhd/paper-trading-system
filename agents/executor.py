"""
Executor Agent - Handles trade entries, exits, and slippage.
"""
import asyncio
import inspect
import logging
import random
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Optional

from agents.base import BaseAgent
from agents.scanner import MockDataProvider
from shared.config import DEFAULT_CONFIG, ExecutorConfig
from shared.models import (
    AgentMessage,
    PositionSize,
    RugCheckResult,
    ScanSignal,
    SignalType,
    TradeOrder,
    TradeStatus,
    utcnow,
)

if TYPE_CHECKING:
    from agents.equity_tracker import EquityTrackerAgent


class MockExecutor:
    """Mock trade executor for paper trading simulation."""

    def __init__(
        self,
        config: ExecutorConfig,
        price_source: Callable[[str], float] | None = None,
    ):
        self.config = config
        # Must be the same source the scanner reads, otherwise fills and
        # valuations would not match the prices that triggered the signal.
        self.price_source = price_source or MockDataProvider(DEFAULT_CONFIG.scanner).get_price
        self.logger = logging.getLogger("mock_executor")

    async def execute_order(self, order: TradeOrder, current_price: float) -> TradeOrder:
        """
        Simulate order execution with latency, slippage and fees.

        A buy spends ``size_usd`` and receives fewer tokens as slippage rises.
        A sell disposes of ``size_tokens`` and receives fewer dollars.
        """
        await asyncio.sleep(self.config.execution_delay_ms / 1000)

        # Larger orders slip more (doubling at $10k), plus some noise
        size_factor = min(order.size_usd / 10000, 1.0)
        slippage = self.config.base_slippage * (1 + size_factor) * random.uniform(0.5, 1.5)

        if order.side == SignalType.BUY:
            if slippage > self.config.max_slippage_tolerance:
                order.status = TradeStatus.REJECTED
                self.logger.warning(f"Rejected {order.pair}: slippage {slippage:.2%} too high")
                return order

            if random.random() < self.config.partial_fill_probability:
                fill_ratio = random.uniform(0.3, 0.9)
                order.size_usd *= fill_ratio
                self.logger.warning(f"Partial fill: {fill_ratio*100:.0f}%")

            order.executed_price = current_price * (1 + slippage)
            order.size_tokens = order.size_usd / order.executed_price
        else:
            order.executed_price = current_price * (1 - min(slippage, 1.0))
            order.size_usd = order.size_tokens * order.executed_price

        order.fees_usd = order.size_usd * self.config.fee_rate
        order.status = TradeStatus.EXECUTED
        order.executed_at = utcnow()
        return order

    async def get_current_price(self, pair: str) -> float:
        """Get current market price for a pair."""
        return self.price_source(pair)


class ExecutorAgent(BaseAgent):
    """
    Executor Agent - Handles trade execution with slippage, fees, and latency simulation.

    Long-only: BUY signals open at most one position per pair, SELL signals close
    the position if one is held and are ignored otherwise.
    """

    def __init__(
        self,
        message_bus,
        config: ExecutorConfig | None = None,
        executor: MockExecutor | None = None,
        portfolio: Optional["EquityTrackerAgent"] = None,
    ):
        super().__init__("executor", message_bus, config or DEFAULT_CONFIG.executor)
        self.executor = executor or MockExecutor(self.config)
        self.portfolio = portfolio
        # Serialises check-then-trade so concurrent signals cannot overspend
        # cash or sell the same position twice.
        self._order_lock = asyncio.Lock()

    async def initialize(self) -> None:
        """Initialize executor."""
        self.logger.info("Executor agent initialized")
        self.logger.info(f"Base slippage: {self.config.base_slippage*100:.1f}%")
        self.logger.info(f"Fee rate: {self.config.fee_rate*100:.2f}%")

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
            if message.message_type == "position_size":
                await self._handle_position_size(message)
            elif message.message_type == "exit_signal":
                await self._close_position(
                    message.payload["pair"],
                    message.payload.get("reason", "signal"),
                    message.correlation_id,
                )

        except Exception as e:
            self.logger.error(f"Error processing message: {e}")
            self._record_error()
        finally:
            self._record_activity((time.time() - start_time) * 1000)

    async def _handle_position_size(self, message: AgentMessage) -> None:
        """Turn a sized signal into an entry or an exit."""
        signal_data = message.payload.get("signal")
        rug_check_data = message.payload.get("rug_check")
        position_size_data = message.payload.get("position_size")

        if not all([signal_data, rug_check_data, position_size_data]):
            self.logger.warning("Missing data for order creation")
            return

        signal = ScanSignal(**signal_data)
        pair = str(signal.pair)

        if signal.signal_type != SignalType.BUY:
            await self._close_position(pair, "sell signal", message.correlation_id)
            return

        rug_check = RugCheckResult(**rug_check_data)
        position_size = PositionSize(**position_size_data)

        async with self._order_lock:
            size_usd = position_size.recommended_size_usd
            if self.portfolio:
                blocker = self.portfolio.entry_blocker(pair, size_usd * (1 + self.config.fee_rate))
                if blocker:
                    self.logger.info(f"Skipping buy {pair}: {blocker}")
                    return

            current_price = await self.executor.get_current_price(pair)
            order = TradeOrder(
                pair=signal.pair,
                side=SignalType.BUY,
                size_usd=size_usd,
                size_tokens=position_size.recommended_size_tokens,
                price=current_price,
                slippage_tolerance=self.config.max_slippage_tolerance,
                metadata={
                    "signal_confidence": signal.confidence,
                    "rug_check_risk": rug_check.risk_score,
                    "kelly_fraction": position_size.kelly_fraction,
                },
            )
            await self._execute(
                order,
                message.correlation_id,
                signal=signal.__dict__,
                rug_check=rug_check.__dict__,
                position_size=position_size.__dict__,
            )

    async def _close_position(self, pair: str, reason: str, correlation_id: str | None) -> None:
        """Sell the whole open position for a pair, if there is one."""
        async with self._order_lock:
            position = self.portfolio.get_position(pair) if self.portfolio else None
            if not position:
                self.logger.debug(f"Ignoring exit for {pair}: no open position")
                return

            current_price = await self.executor.get_current_price(pair)
            order = TradeOrder(
                pair=pair,
                side=SignalType.SELL,
                size_usd=position["size_tokens"] * current_price,
                size_tokens=position["size_tokens"],
                price=current_price,
                metadata={"exit_reason": reason},
            )
            await self._execute(order, correlation_id)

    async def _execute(self, order: TradeOrder, correlation_id: str | None, **context) -> None:
        """Execute an order and report the fill to the logger and equity tracker."""
        order = await self.executor.execute_order(order, order.price)
        if order.status != TradeStatus.EXECUTED:
            return

        for agent, payload in (
            ("trade_logger", {"order": order.__dict__, **context}),
            ("equity_tracker", {"order": order.__dict__}),
        ):
            await self.send_message(agent, "trade_executed", payload, correlation_id)

        self.logger.info(
            f"Executed {order.side.value} {order.pair}: "
            f"${order.size_usd:.2f} @ ${order.executed_price:.6f}"
        )

    async def shutdown(self) -> None:
        """Shutdown executor."""
        self.logger.info("Executor agent shutdown complete")
