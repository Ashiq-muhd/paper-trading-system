"""
Trade Logger Agent - Records every trade and its reasoning.
"""
import asyncio
import json
import time
from datetime import datetime
from typing import Dict, Any, Optional, List
import logging
from pathlib import Path

from agents.base import BaseAgent
from shared.models import (
    ScanSignal, RugCheckResult, PositionSize, TradeOrder, TradeRecord, TradeStatus, SignalType, AgentMessage
)
from shared.config import TradeLoggerConfig, DEFAULT_CONFIG


class TradeLoggerAgent(BaseAgent):
    """
    Trade Logger Agent - Records all trades with full context for analysis.
    Maintains a complete audit trail of every trading decision.
    """

    def __init__(
        self,
        message_bus,
        config: Optional[TradeLoggerConfig] = None,
    ):
        super().__init__("trade_logger", message_bus, config or DEFAULT_CONFIG.trade_logger)
        self._trades: List[TradeRecord] = []
        self._open_positions: Dict[str, TradeRecord] = {}  # pair -> TradeRecord
        self._log_file_path = Path(self.config.log_file_path)
        self._log_file_path.parent.mkdir(parents=True, exist_ok=True)

    async def initialize(self) -> None:
        """Initialize trade logger."""
        self.logger.info("Trade Logger agent initialized")
        self.logger.info(f"Logging to: {self._log_file_path}")

        # Load existing trades if file exists
        await self._load_trades()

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
            if message.message_type == "trade_executed":
                await self._handle_trade_executed(message)
            elif message.message_type == "get_trades":
                await self._handle_get_trades(message)
            elif message.message_type == "get_open_positions":
                await self._handle_get_open_positions(message)
            elif message.message_type == "get_trade_stats":
                await self._handle_get_trade_stats(message)

        except Exception as e:
            self.logger.error(f"Error processing message: {e}")
            self._record_error()
        finally:
            self._record_activity((time.time() - start_time) * 1000)

    async def _handle_trade_executed(self, message: AgentMessage) -> None:
        """Handle executed trade from executor."""
        order_data = message.payload.get("order")
        signal_data = message.payload.get("signal")
        rug_check_data = message.payload.get("rug_check")
        position_size_data = message.payload.get("position_size")

        if not order_data:
            self.logger.warning("Received trade_executed without order data")
            return

        order = TradeOrder(**order_data)
        signal = ScanSignal(**signal_data) if signal_data else None
        rug_check = RugCheckResult(**rug_check_data) if rug_check_data else None
        position_size = PositionSize(**position_size_data) if position_size_data else None

        # Check if this is an entry or exit
        pair_key = str(order.pair)

        if order.side == SignalType.BUY:
            # New position entry
            trade = TradeRecord(
                order_id=order.id,
                pair=order.pair,
                side=order.side,
                entry_price=order.executed_price or order.price,
                size_usd=order.size_usd,
                size_tokens=order.size_tokens,
                fees_usd=order.fees_usd,
                entry_time=order.executed_at or datetime.utcnow(),
                scanner_signal=signal,
                rug_check=rug_check,
                position_size=position_size,
                reasoning=self._generate_reasoning(signal, rug_check, position_size),
                status=TradeStatus.EXECUTED,
            )

            self._open_positions[pair_key] = trade

        else:  # SELL - closing position
            # Find matching open position
            open_trade = self._open_positions.get(pair_key)
            if open_trade:
                # Close the position
                hold_time = (order.executed_at or datetime.utcnow()) - open_trade.entry_time

                open_trade.exit_price = order.executed_price or order.price
                open_trade.exit_time = order.executed_at or datetime.utcnow()
                open_trade.hold_time_seconds = hold_time.total_seconds()
                open_trade.fees_usd += order.fees_usd

                # Calculate P&L
                if open_trade.side == SignalType.BUY:
                    pnl_usd = (open_trade.exit_price - open_trade.entry_price) * open_trade.size_tokens
                else:
                    pnl_usd = (open_trade.entry_price - open_trade.exit_price) * open_trade.size_tokens

                open_trade.pnl_usd = pnl_usd - open_trade.fees_usd
                open_trade.pnl_pct = (open_trade.pnl_usd / open_trade.size_usd) * 100 if open_trade.size_usd > 0 else 0

                # Move to completed trades
                self._trades.append(open_trade)
                del self._open_positions[pair_key]

                trade = open_trade

                self.logger.info(
                    f"Closed {trade.pair}: P&L=${trade.pnl_usd:.2f} ({trade.pnl_pct:.2f}%) "
                    f"after {trade.hold_time_seconds/60:.1f}min"
                )
            else:
                # No matching open position - could be a short or error
                trade = TradeRecord(
                    order_id=order.id,
                    pair=order.pair,
                    side=order.side,
                    entry_price=order.executed_price or order.price,
                    exit_price=order.executed_price or order.price,
                    size_usd=order.size_usd,
                    size_tokens=order.size_tokens,
                    fees_usd=order.fees_usd,
                    entry_time=order.executed_at or datetime.utcnow(),
                    exit_time=order.executed_at or datetime.utcnow(),
                    reasoning="Exit without matching entry",
                    status=TradeStatus.EXECUTED,
                )
                self._trades.append(trade)

        # Persist to file
        await self._persist_trade(trade)

        # Notify equity tracker
        await self.send_message(
            to_agent="equity_tracker",
            message_type="trade_logged",
            payload={"trade": trade.__dict__},
            correlation_id=message.correlation_id,
        )

    def _generate_reasoning(
        self,
        signal: Optional[ScanSignal],
        rug_check: Optional[RugCheckResult],
        position_size: Optional[PositionSize],
    ) -> str:
        """Generate human-readable reasoning for the trade."""
        parts = []

        if signal:
            parts.append(
                f"Scanner: {signal.signal_type.value.upper()} signal "
                f"(confidence={signal.confidence:.2f}, "
                f"volume_spike={signal.volume_spike_ratio:.1f}x, "
                f"momentum={signal.price_momentum:.2%})"
            )

        if rug_check:
            parts.append(
                f"RugCheck: {rug_check.risk_level.value.upper()} risk "
                f"(score={rug_check.risk_score:.2f}, "
                f"checks_passed={rug_check.details.get('passed_checks', 0)}/{rug_check.details.get('total_checks', 0)})"
            )

        if position_size:
            parts.append(
                f"Sizer: ${position_size.recommended_size_usd:.2f} "
                f"({position_size.max_position_pct*100:.1f}% equity, "
                f"kelly={position_size.kelly_fraction:.2f})"
            )

        return " | ".join(parts)

    async def _persist_trade(self, trade: TradeRecord) -> None:
        """Persist trade to JSONL file."""
        if not self.config.log_to_file:
            return

        try:
            # Convert to JSON-serializable dict
            trade_dict = trade.__dict__.copy()
            # Convert datetime objects to ISO strings
            for key, value in trade_dict.items():
                if isinstance(value, datetime):
                    trade_dict[key] = value.isoformat()
                elif hasattr(value, '__dict__'):
                    # Handle nested objects
                    trade_dict[key] = self._serialize_obj(value)

            with open(self._log_file_path, "a") as f:
                f.write(json.dumps(trade_dict) + "\n")

        except Exception as e:
            self.logger.error(f"Error persisting trade: {e}")

    def _serialize_obj(self, obj: Any) -> Any:
        """Recursively serialize an object to JSON-compatible format."""
        if obj is None:
            return None
        if isinstance(obj, (str, int, float, bool)):
            return obj
        if isinstance(obj, datetime):
            return obj.isoformat()
        if isinstance(obj, (list, tuple)):
            return [self._serialize_obj(item) for item in obj]
        if isinstance(obj, dict):
            return {k: self._serialize_obj(v) for k, v in obj.items()}
        if hasattr(obj, '__dict__'):
            return {k: self._serialize_obj(v) for k, v in obj.__dict__.items()}
        return str(obj)

    async def _load_trades(self) -> None:
        """Load trades from log file."""
        if not self._log_file_path.exists():
            return

        try:
            with open(self._log_file_path, "r") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    # We store simplified version, full reconstruction would need more work
                    # For now, just count
                    pass
            self.logger.info(f"Loaded trade history from {self._log_file_path}")
        except Exception as e:
            self.logger.error(f"Error loading trades: {e}")

    async def _handle_get_trades(self, message: AgentMessage) -> None:
        """Handle request for trade history."""
        limit = message.payload.get("limit", 100)
        trades = self._trades[-limit:]

        await self.send_message(
            to_agent=message.from_agent,
            message_type="trades_response",
            payload={"trades": [self._trade_to_dict(t) for t in trades]},
            correlation_id=message.correlation_id,
        )

    async def _handle_get_open_positions(self, message: AgentMessage) -> None:
        """Handle request for open positions."""
        positions = list(self._open_positions.values())

        await self.send_message(
            to_agent=message.from_agent,
            message_type="open_positions_response",
            payload={"positions": [self._trade_to_dict(p) for p in positions]},
            correlation_id=message.correlation_id,
        )

    async def _handle_get_trade_stats(self, message: AgentMessage) -> None:
        """Handle request for trade statistics."""
        stats = self._calculate_stats()

        await self.send_message(
            to_agent=message.from_agent,
            message_type="trade_stats_response",
            payload={"stats": stats},
            correlation_id=message.correlation_id,
        )

    def _trade_to_dict(self, trade: TradeRecord) -> Dict[str, Any]:
        """Convert trade to dictionary for serialization."""
        d = trade.__dict__.copy()
        for key, value in d.items():
            if isinstance(value, datetime):
                d[key] = value.isoformat()
            elif hasattr(value, '__dict__'):
                d[key] = self._serialize_obj(value)
        return d

    def _calculate_stats(self) -> Dict[str, Any]:
        """Calculate trade statistics."""
        completed = [t for t in self._trades if t.exit_time is not None]

        if not completed:
            return {
                "total_trades": 0,
                "winning_trades": 0,
                "losing_trades": 0,
                "win_rate": 0.0,
                "total_pnl_usd": 0.0,
                "avg_pnl_usd": 0.0,
                "avg_hold_time_minutes": 0.0,
            }

        winning = [t for t in completed if t.pnl_usd > 0]
        losing = [t for t in completed if t.pnl_usd <= 0]

        total_pnl = sum(t.pnl_usd for t in completed)
        avg_hold_time = sum(t.hold_time_seconds for t in completed) / len(completed) / 60

        return {
            "total_trades": len(completed),
            "winning_trades": len(winning),
            "losing_trades": len(losing),
            "win_rate": len(winning) / len(completed) * 100,
            "total_pnl_usd": total_pnl,
            "avg_pnl_usd": total_pnl / len(completed),
            "avg_hold_time_minutes": avg_hold_time,
            "best_trade_usd": max(t.pnl_usd for t in completed) if completed else 0,
            "worst_trade_usd": min(t.pnl_usd for t in completed) if completed else 0,
            "open_positions": len(self._open_positions),
        }

    async def shutdown(self) -> None:
        """Shutdown trade logger."""
        self.logger.info(f"Trade Logger shutdown. Total trades: {len(self._trades)}")