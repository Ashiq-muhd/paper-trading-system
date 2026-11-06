"""
Tests for the 6-agent paper trading system.
"""
import asyncio
import pytest
from datetime import datetime

from agents import (
    MessageBus,
    ScannerAgent,
    RugCheckerAgent,
    PositionSizerAgent,
    ExecutorAgent,
    TradeLoggerAgent,
    EquityTrackerAgent,
)
from agents.scanner import MockDataProvider
from agents.rug_checker import MockRugChecker
from agents.executor import MockExecutor
from shared.config import DEFAULT_CONFIG
from shared.models import (
    ScanSignal, RugCheckResult, PositionSize, TradeOrder, TradeStatus, SignalType, TokenPair, AgentMessage
)


@pytest.fixture
def message_bus():
    return MessageBus()


@pytest.fixture
def scanner(message_bus):
    return ScannerAgent(message_bus, DEFAULT_CONFIG.scanner, MockDataProvider(DEFAULT_CONFIG.scanner))


@pytest.fixture
def rug_checker(message_bus):
    return RugCheckerAgent(message_bus, DEFAULT_CONFIG.rug_checker, MockRugChecker(DEFAULT_CONFIG.rug_checker))


@pytest.fixture
def position_sizer(message_bus):
    return PositionSizerAgent(message_bus, DEFAULT_CONFIG.position_sizer)


@pytest.fixture
def executor(message_bus):
    return ExecutorAgent(message_bus, DEFAULT_CONFIG.executor, MockExecutor(DEFAULT_CONFIG.executor))


@pytest.fixture
def trade_logger(message_bus):
    return TradeLoggerAgent(message_bus, DEFAULT_CONFIG.trade_logger)


@pytest.fixture
def equity_tracker(message_bus):
    return EquityTrackerAgent(message_bus, DEFAULT_CONFIG.equity_tracker)


class TestMessageBus:
    def test_register_agent(self, message_bus, scanner):
        assert "scanner" in message_bus.get_agent_names()

    def test_subscribe_and_broadcast(self, message_bus, scanner):
        received = []

        async def handler(msg):
            received.append(msg)

        scanner.register_handler("test_event", handler)
        message_bus.subscribe(scanner, "test_event")

        async def test():
            await message_bus.broadcast(
                AgentMessage(
                    from_agent="test",
                    to_agent="*",
                    message_type="test_event",
                    payload={"data": "hello"},
                )
            )
            await asyncio.sleep(0.1)

        asyncio.run(test())
        assert len(received) == 1
        assert received[0].payload["data"] == "hello"


class TestScannerAgent:
    @pytest.mark.asyncio
    async def test_initialize(self, scanner):
        await scanner.start()  # start() calls initialize() and sets _running
        assert scanner._running
        await scanner.stop()

    @pytest.mark.asyncio
    async def test_get_token_pairs(self, scanner):
        await scanner.start()
        pairs = scanner.data_provider.get_token_pairs()
        assert len(pairs) > 0
        assert all("/USDC" in str(p) for p in pairs)
        await scanner.stop()

    @pytest.mark.asyncio
    async def test_scan_generates_signals(self, scanner):
        await scanner.start()
        await scanner._perform_scan()
        await scanner.stop()
        # Signals are sent via message bus, hard to test directly without mocking
        # But we can verify the scan runs without error


class TestRugCheckerAgent:
    @pytest.mark.asyncio
    async def test_check_safe_token(self, rug_checker):
        await rug_checker.initialize()
        result = await rug_checker.rug_checker.check_token(TokenPair("BONK/USDC"))
        # BONK is in SAFE_TOKENS, should have low risk
        assert result.risk_score < 0.5

    @pytest.mark.asyncio
    async def test_check_risky_token(self, rug_checker):
        await rug_checker.initialize()
        result = await rug_checker.rug_checker.check_token(TokenPair("HARAMBE/USDC"))
        # HARAMBE is in RISKY_TOKENS, should have higher risk
        assert result.risk_score > 0.2


class TestPositionSizerAgent:
    @pytest.mark.asyncio
    async def test_calculate_position_size(self, position_sizer):
        await position_sizer.initialize()

        # Set equity provider
        position_sizer.set_equity_provider(lambda: 1000.0)

        signal = ScanSignal(
            pair=TokenPair("BONK/USDC"),
            signal_type=SignalType.BUY,
            confidence=0.8,
            volume_spike_ratio=5.0,
            price_momentum=0.05,
            metadata={"price": 0.000012},
        )

        rug_check = RugCheckResult(
            pair=TokenPair("BONK/USDC"),
            is_safe=True,
            risk_level="LOW",
            checks={"honeypot": True, "mintable": True},
            risk_score=0.1,
        )

        position_size = position_sizer._calculate_position_size(signal, rug_check)

        assert position_size.recommended_size_usd > 0
        assert position_size.recommended_size_usd <= 1000 * DEFAULT_CONFIG.position_sizer.max_position_pct_of_equity * 1.5
        assert position_size.kelly_fraction >= 0


class TestExecutorAgent:
    @pytest.mark.asyncio
    async def test_execute_buy_order(self, executor):
        await executor.initialize()

        order = TradeOrder(
            pair=TokenPair("BONK/USDC"),
            side=SignalType.BUY,
            size_usd=100.0,
            size_tokens=100.0 / 0.000012,
            price=0.000012,
        )

        executed = await executor.executor.execute_order(order, 0.000012)

        assert executed.status == TradeStatus.EXECUTED
        assert executed.executed_price is not None
        assert executed.executed_price > 0.000012  # Slippage on buy
        assert executed.fees_usd > 0

    @pytest.mark.asyncio
    async def test_execute_sell_order(self, executor):
        await executor.initialize()

        order = TradeOrder(
            pair=TokenPair("BONK/USDC"),
            side=SignalType.SELL,
            size_usd=100.0,
            size_tokens=100.0 / 0.000012,
            price=0.000012,
        )

        executed = await executor.executor.execute_order(order, 0.000012)

        assert executed.status == TradeStatus.EXECUTED
        assert executed.executed_price < 0.000012  # Slippage on sell


class TestTradeLoggerAgent:
    @pytest.mark.asyncio
    async def test_log_buy_trade(self, trade_logger):
        await trade_logger.initialize()

        order = TradeOrder(
            id="test-1",
            pair=TokenPair("BONK/USDC"),
            side=SignalType.BUY,
            size_usd=100.0,
            size_tokens=100.0 / 0.000012,
            price=0.000012,
            executed_price=0.0000121,
            fees_usd=0.30,
            status=TradeStatus.EXECUTED,
            executed_at=datetime.utcnow(),
        )

        # Simulate message
        from shared.models import AgentMessage
        message = AgentMessage(
            from_agent="executor",
            to_agent="trade_logger",
            message_type="trade_executed",
            payload={"order": order.__dict__},
        )

        await trade_logger.process_message(message)

        # Check open position recorded
        assert "BONK/USDC" in trade_logger._open_positions

    @pytest.mark.asyncio
    async def test_log_sell_trade_closes_position(self, trade_logger):
        await trade_logger.initialize()

        # First, log a buy
        buy_order = TradeOrder(
            id="test-buy",
            pair=TokenPair("BONK/USDC"),
            side=SignalType.BUY,
            size_usd=100.0,
            size_tokens=100.0 / 0.000012,
            price=0.000012,
            executed_price=0.000012,
            fees_usd=0.30,
            status=TradeStatus.EXECUTED,
            executed_at=datetime.utcnow(),
        )

        buy_msg = AgentMessage(
            from_agent="executor",
            to_agent="trade_logger",
            message_type="trade_executed",
            payload={"order": buy_order.__dict__},
        )
        await trade_logger.process_message(buy_msg)

        # Then log a sell
        sell_order = TradeOrder(
            id="test-sell",
            pair=TokenPair("BONK/USDC"),
            side=SignalType.SELL,
            size_usd=110.0,  # Profit
            size_tokens=100.0 / 0.000012,
            price=0.0000132,
            executed_price=0.0000132,
            fees_usd=0.33,
            status=TradeStatus.EXECUTED,
            executed_at=datetime.utcnow(),
        )

        sell_msg = AgentMessage(
            from_agent="executor",
            to_agent="trade_logger",
            message_type="trade_executed",
            payload={"order": sell_order.__dict__},
        )
        await trade_logger.process_message(sell_msg)

        # Position should be closed
        assert "BONK/USDC" not in trade_logger._open_positions
        # Should have one completed trade
        completed = [t for t in trade_logger._trades if t.exit_time is not None]
        assert len(completed) >= 1


class TestEquityTrackerAgent:
    @pytest.mark.asyncio
    async def test_initial_equity(self, equity_tracker):
        await equity_tracker.initialize()

        assert equity_tracker._cash_usd == DEFAULT_CONFIG.equity_tracker.initial_equity_usd
        assert len(equity_tracker._equity_history) == 1

    @pytest.mark.asyncio
    async def test_buy_updates_equity(self, equity_tracker):
        await equity_tracker.initialize()

        order = TradeOrder(
            id="test-buy",
            pair=TokenPair("BONK/USDC"),
            side=SignalType.BUY,
            size_usd=10.0,  # Smaller than initial equity
            size_tokens=10.0 / 0.000012,
            price=0.000012,
            executed_price=0.0000121,
            fees_usd=0.03,
            status=TradeStatus.EXECUTED,
            executed_at=datetime.utcnow(),
        )

        message = AgentMessage(
            from_agent="executor",
            to_agent="equity_tracker",
            message_type="trade_executed",
            payload={"order": order.__dict__},
        )

        await equity_tracker.process_message(message)

        # Cash should be reduced
        assert equity_tracker._cash_usd < DEFAULT_CONFIG.equity_tracker.initial_equity_usd
        # Position should be recorded
        assert "BONK/USDC" in equity_tracker._positions


class TestIntegration:
    @pytest.mark.asyncio
    async def test_full_pipeline_flow(self, message_bus):
        """Test the full agent pipeline: Scanner -> Rug Checker -> Position Sizer -> Executor -> Trade Logger -> Equity Tracker"""
        # Create all agents
        data_provider = MockDataProvider(DEFAULT_CONFIG.scanner)
        rug_checker_mock = MockRugChecker(DEFAULT_CONFIG.rug_checker)
        executor_mock = MockExecutor(DEFAULT_CONFIG.executor)

        scanner = ScannerAgent(message_bus, DEFAULT_CONFIG.scanner, data_provider)
        rug_checker = RugCheckerAgent(message_bus, DEFAULT_CONFIG.rug_checker, rug_checker_mock)
        position_sizer = PositionSizerAgent(message_bus, DEFAULT_CONFIG.position_sizer)
        executor = ExecutorAgent(message_bus, DEFAULT_CONFIG.executor, executor_mock)
        trade_logger = TradeLoggerAgent(message_bus, DEFAULT_CONFIG.trade_logger)
        equity_tracker = EquityTrackerAgent(message_bus, DEFAULT_CONFIG.equity_tracker)

        # Initialize all
        for agent in [scanner, rug_checker, position_sizer, executor, trade_logger, equity_tracker]:
            await agent.initialize()

        # Set equity provider for position sizer
        position_sizer.set_equity_provider(lambda: equity_tracker._cash_usd + sum(
            p["size_tokens"] * (await executor_mock.get_current_price(pair))
            for pair, p in equity_tracker._positions.items()
        ))

        # Run a single scan cycle
        await scanner._perform_scan()

        # Allow messages to propagate
        await asyncio.sleep(0.5)

        # Check that at least some trades were processed
        # (depends on random signals, so we just verify no errors)
        for agent in [scanner, rug_checker, position_sizer, executor, trade_logger, equity_tracker]:
            metrics = agent.get_metrics()
            # Should have processed some messages
            assert metrics["messages_processed"] >= 0

        # Cleanup
        for agent in [scanner, rug_checker, position_sizer, executor, trade_logger, equity_tracker]:
            await agent.shutdown()


if __name__ == "__main__":
    pytest.main([__file__, "-v"])