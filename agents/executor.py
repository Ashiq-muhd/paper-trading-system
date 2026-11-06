"""
Executor Agent - Handles trade entries, exits, and slippage.
"""
import asyncio
import random
import time
from datetime import datetime
from typing import Dict, Any, Optional
import logging

from agents.base import BaseAgent
from shared.models import (
    ScanSignal, RugCheckResult, PositionSize, TradeOrder, TradeStatus, SignalType, AgentMessage
)
from shared.config import ExecutorConfig, DEFAULT_CONFIG


class MockExecutor:
    """Mock trade executor for paper trading simulation."""

    def __init__(self, config: ExecutorConfig):
        self.config = config
        self._price_impact_factor = 0.0001  # Price impact per $1000
        self.logger = logging.getLogger("mock_executor")

    async def execute_order(self, order: TradeOrder, current_price: float) -> TradeOrder:
        """Simulate order execution with slippage and fees."""
        # Simulate network latency
        await asyncio.sleep(self.config.execution_delay_ms / 1000)

        # Calculate slippage based on order size and liquidity
        order_size_usd = order.size_usd
        base_slippage = self.config.default_slippage_tolerance

        # Larger orders = more slippage
        size_factor = min(order_size_usd / 10000, 1.0)  # Cap at $10k
        slippage = base_slippage * (1 + size_factor)

        # Add randomness
        slippage *= random.uniform(0.5, 1.5)
        slippage = min(slippage, self.config.max_slippage_tolerance)

        # Determine execution price with slippage
        if order.side == SignalType.BUY:
            # Buy at higher price (positive slippage)
            executed_price = current_price * (1 + slippage)
        else:
            # Sell at lower price (negative slippage)
            executed_price = current_price * (1 - slippage)

        # Check for partial fill
        if random.random() < self.config.partial_fill_probability:
            fill_ratio = random.uniform(0.3, 0.9)
            executed_size_usd = order.size_usd * fill_ratio
            executed_size_tokens = order.size_tokens * fill_ratio
            self.logger.warning(f"Partial fill: {fill_ratio*100:.0f}%")
        else:
            executed_size_usd = order.size_usd
            executed_size_tokens = order.size_tokens

        # Calculate fees
        fees_usd = executed_size_usd * self.config.fee_rate

        # Update order
        order.status = TradeStatus.EXECUTED
        order.executed_at = datetime.utcnow()
        order.executed_price = executed_price
        order.size_usd = executed_size_usd
        order.size_tokens = executed_size_tokens
        order.fees_usd = fees_usd

        return order

    async def get_current_price(self, pair: str) -> float:
        """Get current market price for a pair."""
        # In real implementation, this would fetch from an exchange
        # For mock, return a reasonable price
        base_prices = {
            "BONK/USDC": 0.000012,
            "WIF/USDC": 1.85,
            "POPCAT/USDC": 0.42,
            "MEW/USDC": 0.0038,
            "PONKE/USDC": 0.28,
            "MICHI/USDC": 0.055,
            "SAMO/USDC": 0.0042,
            "MYRO/USDC": 0.089,
            "BOME/USDC": 0.0067,
            "SLERF/USDC": 0.12,
            "HARAMBE/USDC": 0.000034,
            "CHILLGUY/USDC": 0.00089,
            "SPX/USDC": 0.45,
            "GIGA/USDC": 0.023,
            "MOODENG/USDC": 0.00018,
        }
        return base_prices.get(pair, 1.0)


class ExecutorAgent(BaseAgent):
    """
    Executor Agent - Handles trade execution with slippage, fees, and latency simulation.
    """

    def __init__(
        self,
        message_bus,
        config: Optional[ExecutorConfig] = None,
        executor: Optional[MockExecutor] = None,
    ):
        super().__init__("executor", message_bus, config or DEFAULT_CONFIG.executor)
        self.executor = executor or MockExecutor(self.config)
        self._pending_orders: Dict[str, TradeOrder] = {}

    async def initialize(self) -> None:
        """Initialize executor."""
        self.logger.info("Executor agent initialized")
        self.logger.info(f"Slippage tolerance: {self.config.default_slippage_tolerance*100:.1f}%")
        self.logger.info(f"Fee rate: {self.config.fee_rate*100:.2f}%")

    async def process_message(self, message: AgentMessage) -> None:
        """Process incoming messages."""
        start_time = time.time()

        try:
            # First check for registered handlers (base class mechanism)
            if message.message_type in self._handlers:
                handler = self._handlers[message.message_type]
                if asyncio.iscoroutinefunction(handler):
                    await handler(message)
                else:
                    handler(message)

            # Then check for built-in message types
            if message.message_type == "position_size":
                await self._handle_position_size(message)
            elif message.message_type == "exit_signal":
                await self._handle_exit_signal(message)
            elif message.message_type == "cancel_order":
                await self._handle_cancel_order(message)

        except Exception as e:
            self.logger.error(f"Error processing message: {e}")
            self._record_error()
        finally:
            self._record_activity((time.time() - start_time) * 1000)

    async def _handle_position_size(self, message: AgentMessage) -> None:
        """Handle position size and create/execute order."""
        signal_data = message.payload.get("signal")
        rug_check_data = message.payload.get("rug_check")
        position_size_data = message.payload.get("position_size")

        if not all([signal_data, rug_check_data, position_size_data]):
            self.logger.warning("Missing data for order creation")
            return

        signal = ScanSignal(**signal_data)
        rug_check = RugCheckResult(**rug_check_data)
        position_size = PositionSize(**position_size_data)

        # Get current price
        current_price = await self.executor.get_current_price(str(signal.pair))

        # Create order
        order = TradeOrder(
            pair=signal.pair,
            side=signal.signal_type,
            size_usd=position_size.recommended_size_usd,
            size_tokens=position_size.recommended_size_tokens,
            price=current_price,
            slippage_tolerance=self.config.default_slippage_tolerance,
            metadata={
                "signal_confidence": signal.confidence,
                "rug_check_risk": rug_check.risk_score,
                "kelly_fraction": position_size.kelly_fraction,
            }
        )

        self._pending_orders[order.id] = order

        # Execute order
        executed_order = await self.executor.execute_order(order, current_price)

        # Send executed order to trade logger
        await self.send_message(
            to_agent="trade_logger",
            message_type="trade_executed",
            payload={
                "order": executed_order.__dict__,
                "signal": signal.__dict__,
                "rug_check": rug_check.__dict__,
                "position_size": position_size.__dict__,
            },
            correlation_id=message.correlation_id,
        )

        # Also notify equity tracker
        await self.send_message(
            to_agent="equity_tracker",
            message_type="trade_executed",
            payload={"order": executed_order.__dict__},
            correlation_id=message.correlation_id,
        )

        self.logger.info(
            f"Executed {executed_order.side.value} {executed_order.pair}: "
            f"${executed_order.size_usd:.2f} @ ${executed_order.executed_price:.6f} "
            f"(slippage: {abs(executed_order.executed_price - current_price)/current_price*100:.2f}%)"
        )

    async def _handle_exit_signal(self, message: AgentMessage) -> None:
        """Handle exit signal for an existing position."""
        # This would close an existing position
        # For simplicity, we'll create a opposite order
        pair = message.payload.get("pair")
        size_usd = message.payload.get("size_usd", 0)
        size_tokens = message.payload.get("size_tokens", 0)
        side = SignalType.SELL if message.payload.get("current_side") == "buy" else SignalType.BUY

        if not pair or size_usd <= 0:
            return

        current_price = await self.executor.get_current_price(pair)

        order = TradeOrder(
            pair=pair,
            side=side,
            size_usd=size_usd,
            size_tokens=size_tokens,
            price=current_price,
            slippage_tolerance=self.config.default_slippage_tolerance,
            metadata={"exit_reason": message.payload.get("reason", "signal")},
        )

        executed_order = await self.executor.execute_order(order, current_price)

        await self.send_message(
            to_agent="trade_logger",
            message_type="trade_executed",
            payload={"order": executed_order.__dict__},
            correlation_id=message.correlation_id,
        )

        await self.send_message(
            to_agent="equity_tracker",
            message_type="trade_executed",
            payload={"order": executed_order.__dict__},
            correlation_id=message.correlation_id,
        )

    async def _handle_cancel_order(self, message: AgentMessage) -> None:
        """Handle order cancellation."""
        order_id = message.payload.get("order_id")
        if order_id in self._pending_orders:
            order = self._pending_orders[order_id]
            order.status = TradeStatus.CANCELLED
            self.logger.info(f"Cancelled order {order_id}")

    async def shutdown(self) -> None:
        """Shutdown executor."""
        self.logger.info("Executor agent shutdown complete")