"""End-to-end tests of the trading rules and the accounting behind them."""
import json
import random

import pytest
from fastapi.testclient import TestClient

from agents.equity_tracker import profit_factor
from dashboard.server import create_dashboard_app
from main import TradingSystem
from shared.config import SystemConfig
from shared.models import (
    PositionSize,
    RiskLevel,
    RugCheckResult,
    ScanSignal,
    SignalType,
    TokenPair,
    TradeRecord,
)

PAIR = "WIF/USDC"


@pytest.fixture
async def system():
    """A full system whose prices only move when a test moves them."""
    random.seed(1)
    config = SystemConfig()
    config.equity_tracker.initial_equity_usd = 1000.0
    config.executor.execution_delay_ms = 0
    config.executor.partial_fill_probability = 0
    config.scanner.scan_interval_seconds = 3600
    config.equity_tracker.update_interval_seconds = 3600
    system = TradingSystem(config)
    await system.initialize()
    await system.scanner.stop_scanning()
    await system.equity_tracker.stop_updates()
    yield system
    await system.stop()


def set_price(system, pair, price):
    system.data_provider._price_history[pair.split("/")[0]] = [price]


async def signal(system, side, pair=PAIR, size_usd=100.0):
    """Send a sized signal straight to the executor."""
    await system.position_sizer.send_message("executor", "position_size", {
        "signal": ScanSignal(TokenPair(pair), side, 0.8, 5.0, 0.05).__dict__,
        "rug_check": RugCheckResult(TokenPair(pair), True, RiskLevel.LOW, {}, 0.0).__dict__,
        "position_size": PositionSize(TokenPair(pair), size_usd, 0, 0.1, 0.25, size_usd).__dict__,
    })


async def test_fill_uses_scanner_price_and_slippage_costs_tokens(system):
    set_price(system, PAIR, 5.0)
    await signal(system, SignalType.BUY)
    position = system.equity_tracker.get_position(PAIR)
    assert 5.0 < position["entry_price"] < 5.1
    assert position["size_tokens"] == pytest.approx(100 / position["entry_price"])


async def test_round_trip_cash_matches_realized_pnl(system):
    set_price(system, PAIR, 2.0)
    await signal(system, SignalType.BUY)
    set_price(system, PAIR, 3.0)
    await signal(system, SignalType.SELL)

    tracker = system.equity_tracker
    assert tracker.get_position(PAIR) is None
    [trade] = system.trade_logger._trades
    assert trade.pnl_usd > 0
    assert tracker._cash_usd == pytest.approx(1000 + trade.pnl_usd)


async def test_books_balance_over_a_long_random_run(system):
    system.config.executor.partial_fill_probability = 0.2
    for _ in range(300):
        await system.scanner._perform_scan()
        await system.equity_tracker.check_exits()

    tracker, trades = system.equity_tracker, system.trade_logger._trades
    assert len(trades) > 10
    assert set(tracker._positions) == set(system.trade_logger._open_positions)
    assert tracker._cash_usd >= 0

    for pair in list(tracker._positions):
        await signal(system, SignalType.SELL, pair)
    assert not tracker._positions
    assert tracker._cash_usd == pytest.approx(1000 + sum(t.pnl_usd for t in trades))


async def test_sell_without_position_is_ignored(system):
    await signal(system, SignalType.SELL)
    assert system.equity_tracker._cash_usd == 1000
    assert system.trade_logger._trades == []


async def test_entry_limits(system):
    tracker = system.equity_tracker
    await signal(system, SignalType.BUY, size_usd=5000)
    assert not tracker._positions  # cannot afford it

    await signal(system, SignalType.BUY)
    cash = tracker._cash_usd
    await signal(system, SignalType.BUY)
    assert tracker._cash_usd == cash  # one position per pair

    tracker.max_positions = 1
    await signal(system, SignalType.BUY, "BONK/USDC")
    assert list(tracker._positions) == [PAIR]


@pytest.mark.parametrize("price, reason", [(0.85, "stop loss"), (1.30, "take profit")])
async def test_automatic_exits(system, price, reason):
    set_price(system, PAIR, 1.0)
    await signal(system, SignalType.BUY)
    await system.equity_tracker.check_exits()
    assert system.equity_tracker.get_position(PAIR)

    set_price(system, PAIR, price)
    await system.equity_tracker.check_exits()
    assert system.equity_tracker.get_position(PAIR) is None
    assert reason in system.trade_logger._trades[0].reasoning


async def test_excessive_slippage_is_rejected(system):
    system.config.executor.max_slippage_tolerance = 0.0001
    await signal(system, SignalType.BUY)
    assert not system.equity_tracker._positions


async def test_max_drawdown_survives_recovery(system):
    tracker = system.equity_tracker
    for cash in (1000, 800, 1000):
        tracker._cash_usd = cash
        await tracker._record_snapshot()
    latest = tracker._equity_history[-1]
    assert latest.drawdown_pct == 0
    assert latest.max_drawdown_pct == pytest.approx(20)


def test_profit_factor_is_gross_profit_over_gross_loss():
    def trade(pnl):
        return TradeRecord("id", TokenPair(PAIR), SignalType.BUY, 1.0, pnl_usd=pnl)

    assert profit_factor([trade(10), trade(10), trade(-5)]) == pytest.approx(4)
    assert profit_factor([trade(10)]) is None


async def test_trade_log_is_valid_jsonl(system, tmp_path):
    await signal(system, SignalType.BUY)
    lines = (tmp_path / "data/trades.jsonl").read_text(encoding="utf-8").splitlines()
    assert json.loads(lines[0])["pair"] == PAIR


async def test_dashboard_api(system):
    await signal(system, SignalType.BUY)
    await signal(system, SignalType.SELL)
    await signal(system, SignalType.BUY, "BONK/USDC")
    client = TestClient(create_dashboard_app(system))
    equity = client.get("/api/status").json()["equity"]
    assert equity["initial_equity_usd"] == 1000
    assert equity["profit_factor"] == 0  # one losing round trip
    assert "<html" in client.get("/").text
    assert client.get("/api/equity").json()["open_positions"] == 1
    assert client.get("/api/positions").json()["positions"][0]["pair"] == "BONK/USDC"
    assert len(client.get("/api/trades").json()["trades"]) == 1
    assert client.get("/api/performance").json()["total_trades"] == 1
    for path in ("status", "agents", "equity/history", "health"):
        assert client.get(f"/api/{path}").status_code == 200
