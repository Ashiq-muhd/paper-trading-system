"""
Position Sizer Agent - Calculates position sizes based on equity and risk.
"""
import time
import math
from typing import Dict, Any, Optional
import logging

from agents.base import BaseAgent
from shared.models import (
    ScanSignal, RugCheckResult, PositionSize, TokenPair, AgentMessage
)
from shared.config import PositionSizerConfig, DEFAULT_CONFIG


class PositionSizerAgent(BaseAgent):
    """
    Position Sizer Agent - Calculates optimal position sizes using
    Kelly criterion, fixed fractional, and volatility-adjusted methods.
    """

    def __init__(
        self,
        message_bus,
        config: Optional[PositionSizerConfig] = None,
        equity_provider: Optional[callable] = None,
    ):
        super().__init__("position_sizer", message_bus, config or DEFAULT_CONFIG.position_sizer)
        self.equity_provider = equity_provider  # Callable that returns current equity
        self._last_equity = 0.0

    async def initialize(self) -> None:
        """Initialize position sizer."""
        self.logger.info("Position Sizer agent initialized")
        self.logger.info(f"Max position: {self.config.max_position_pct_of_equity*100:.1f}% of equity")
        self.logger.info(f"Risk per trade: {self.config.risk_per_trade_pct*100:.1f}%")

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
            if message.message_type == "rug_check_result":
                await self._handle_rug_check_result(message)
            elif message.message_type == "size_request":
                await self._handle_size_request(message)

        except Exception as e:
            self.logger.error(f"Error processing message: {e}")
            self._record_error()
        finally:
            self._record_activity((time.time() - start_time) * 1000)

    async def _handle_rug_check_result(self, message: AgentMessage) -> None:
        """Handle rug check result and calculate position size."""
        signal_data = message.payload.get("signal")
        rug_check_data = message.payload.get("rug_check")

        if not signal_data or not rug_check_data:
            self.logger.warning("Missing signal or rug_check data")
            return

        signal = ScanSignal(**signal_data)
        rug_check = RugCheckResult(**rug_check_data)

        # Skip if rug check failed
        if not rug_check.is_safe:
            self.logger.info(f"Skipping {signal.pair}: rug check failed (risk: {rug_check.risk_score:.2f})")
            return

        # Calculate position size
        position_size = self._calculate_position_size(signal, rug_check)

        # Send to executor
        await self.send_message(
            to_agent="executor",
            message_type="position_size",
            payload={
                "signal": signal.__dict__,
                "rug_check": rug_check.__dict__,
                "position_size": position_size.__dict__,
            },
            correlation_id=message.correlation_id,
        )

        self.logger.info(
            f"{signal.pair}: Size=${position_size.confidence_adjusted_size:.2f} "
            f"({position_size.max_position_pct*100:.1f}% equity, "
            f"kelly={position_size.kelly_fraction:.2f})"
        )

    def _calculate_position_size(
        self,
        signal: ScanSignal,
        rug_check: RugCheckResult,
    ) -> PositionSize:
        """Calculate position size based on signal and risk."""
        # Get current equity
        equity = self._get_equity()

        # Base position size from config (percentage of equity)
        base_size_usd = equity * self.config.max_position_pct_of_equity

        # Adjust for signal confidence
        confidence_multiplier = 0.5 + (signal.confidence * 0.5)  # 0.5 to 1.0
        confidence_adjusted = base_size_usd * confidence_multiplier

        # Adjust for rug check risk (lower risk = larger position)
        risk_multiplier = 1.0 - rug_check.risk_score  # 1.0 for safe, lower for risky
        risk_adjusted = confidence_adjusted * risk_multiplier

        # Kelly Criterion calculation
        # Simplified: assume win rate from confidence, risk/reward from signal
        win_prob = 0.5 + (signal.confidence * 0.3)  # 50-80%
        # Assume 2:1 reward:risk for momentum trades
        win_loss_ratio = 2.0
        kelly_fraction = (win_prob * win_loss_ratio - (1 - win_prob)) / win_loss_ratio
        kelly_fraction = max(0, min(kelly_fraction, self.config.kelly_fraction))

        kelly_size_usd = equity * kelly_fraction

        # Use the more conservative of fixed fractional and Kelly
        recommended_size_usd = min(risk_adjusted, kelly_size_usd)

        # Apply min/max bounds
        recommended_size_usd = max(self.config.min_position_usd, recommended_size_usd)
        recommended_size_usd = min(self.config.max_position_usd, recommended_size_usd)

        # Cap at available cash (leave some buffer for fees)
        max_affordable = equity * 0.9  # Keep 10% buffer
        recommended_size_usd = min(recommended_size_usd, max_affordable)

        # Calculate token amount
        price = signal.metadata.get("price", 1.0)
        recommended_size_tokens = recommended_size_usd / price if price > 0 else 0

        # Max position as percentage of equity
        max_position_pct = recommended_size_usd / equity if equity > 0 else 0

        return PositionSize(
            pair=signal.pair,
            recommended_size_usd=recommended_size_usd,
            recommended_size_tokens=recommended_size_tokens,
            max_position_pct=max_position_pct,
            risk_per_trade_pct=self.config.risk_per_trade_pct,
            kelly_fraction=kelly_fraction,
            confidence_adjusted_size=confidence_adjusted,
        )

    async def _handle_size_request(self, message: AgentMessage) -> None:
        """Handle a direct position size request."""
        signal_data = message.payload.get("signal")
        rug_check_data = message.payload.get("rug_check")

        if not signal_data or not rug_check_data:
            return

        signal = ScanSignal(**signal_data)
        rug_check = RugCheckResult(**rug_check_data)

        position_size = self._calculate_position_size(signal, rug_check)

        await self.send_message(
            to_agent=message.from_agent,
            message_type="size_response",
            payload={"position_size": position_size.__dict__},
            correlation_id=message.correlation_id,
        )

    def _get_equity(self) -> float:
        """Get current equity from provider or use last known."""
        if self.equity_provider:
            try:
                self._last_equity = self.equity_provider()
            except Exception as e:
                self.logger.warning(f"Error getting equity: {e}")
        return self._last_equity or self.config.min_position_usd * 10  # Fallback

    def set_equity_provider(self, provider: callable) -> None:
        """Set the equity provider callable."""
        self.equity_provider = provider

    async def shutdown(self) -> None:
        """Shutdown position sizer."""
        self.logger.info("Position Sizer agent shutdown complete")