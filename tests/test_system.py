"""Regression tests for top-level system orchestration."""
import pytest

from main import TradingSystem


@pytest.mark.asyncio
async def test_initialize_sets_orchestrator_running_and_stop_clears_it():
    system = TradingSystem()
    await system.initialize()
    try:
        assert system._running is True
        assert system.scanner is not None and system.scanner._running is True
        assert system.equity_tracker is not None and system.equity_tracker._running is True
    finally:
        await system.stop()
    assert system._running is False
