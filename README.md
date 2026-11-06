# 6-Agent Paper Trading System

A complete, production-ready paper trading system implementing the 6-agent architecture from the Instagram reel:

```
🔍 Scanner → 🛡️ Rug Checker → 📊 Position Sizer → ⚡ Executor → 📝 Trade Logger → 📈 Equity Tracker
```

## Architecture Overview

| Agent | Responsibility |
|-------|---------------|
| **Scanner** | Continuously monitors token pairs for volume spikes and price momentum |
| **Rug Checker** | Screens tokens for honeypots, mintable supply, freezable accounts, unlocked liquidity |
| **Position Sizer** | Calculates optimal position sizes using Kelly Criterion + fixed fractional sizing |
| **Executor** | Simulates trade execution with realistic slippage, fees, and latency |
| **Trade Logger** | Records every trade with full reasoning for audit trail |
| **Equity Tracker** | Maintains real-time equity, P&L, drawdown, Sharpe ratio, and performance metrics |

## Features

- **Full agent pipeline** with message bus communication
- **Real-time dashboard** with WebSocket updates (equity curve, drawdown, positions, trades)
- **Paper trading only** - no real money at risk
- **Mock data providers** for immediate testing (simulates Solana meme tokens)
- **Configurable risk parameters** via config file or environment variables
- **Trade audit trail** with JSONL logging
- **Performance metrics**: Sharpe ratio, win rate, profit factor, max drawdown
- **CLI interface** for interactive monitoring
- **REST API** + WebSocket for dashboard integration

## Quick Start

### 1. Install Dependencies

```bash
cd paper-trading-system
pip install -r requirements.txt
```

### 2. Run the System (CLI)

```bash
python main.py
```

Commands in CLI:
- `status` / `s` - Show current equity and positions
- `trades` / `t` - Show recent trades
- `positions` / `p` - Show open positions
- `performance` / `perf` - Show performance metrics
- `quit` / `q` - Stop the system

### 3. Run the Trading System with Dashboard (Recommended)

Run the trading system and dashboard together in one process:
```bash
python run.py both
```

Then open http://127.0.0.1:8080 in your browser. The dashboard binds to localhost by default and is not exposed to your network.

To run the CLI without the dashboard:
```bash
python main.py
```

The standalone dashboard does not share in-memory state with a separately launched CLI process; use the integrated command for live dashboard metrics.

## Configuration

Environment variables:
```bash
INITIAL_EQUITY=44.82        # Starting simulated balance
RUN_MODE=paper              # Informational label; this implementation always uses mock execution
```

**Execution safety:** this codebase uses `MockDataProvider`, `MockRugChecker`, and `MockExecutor`. It has no live exchange order-submission implementation. Changing `RUN_MODE` does not enable real trading.

Or modify `shared/config.py` directly for:
- Scanner thresholds (volume spike, momentum, liquidity)
- Rug check risk tolerance
- Position sizing limits (max % equity, Kelly fraction)
- Executor slippage and fee rates
- Equity tracker update intervals

## Project Structure

```
paper-trading-system/
├── main.py                 # CLI entry point
├── requirements.txt
├── shared/
│   ├── models.py          # Data models (dataclasses)
│   └── config.py          # Configuration classes
├── agents/
│   ├── base.py            # BaseAgent, MessageBus
│   ├── scanner.py         # Scanner agent + mock data
│   ├── rug_checker.py     # Rug checker + mock checks
│   ├── position_sizer.py  # Kelly + fixed fractional sizing
│   ├── executor.py        # Execution with slippage/fees
│   ├── trade_logger.py    # Trade recording + JSONL log
│   └── equity_tracker.py  # Equity, P&L, metrics
└── dashboard/
    ├── server.py          # FastAPI + WebSocket server
    └── static/
        └── index.html     # Real-time dashboard UI
```

## Extending the System

### Add Real Data Sources

Replace `MockDataProvider` in `agents/scanner.py` with a real DEX API client (DexScreener, Birdeye, etc.)

### Add Real Rug Checks

Replace `MockRugChecker` in `agents/rug_checker.py` with on-chain analysis (TokenSniffer, GoPlus, etc.)

### Add Real Execution

Replace `MockExecutor` in `agents/executor.py` with a DEX SDK (Jupiter, Raydium, Orca) for actual paper trading on testnet

### Add Notifications

Add a `NotifierAgent` that subscribes to `trade_executed` messages and sends Discord/Telegram/email alerts

## Design Principles

1. **Separation of concerns** - Each agent has a single responsibility
2. **Message-driven** - Agents communicate via async message bus (easy to test, replace, scale)
3. **Observability first** - Every decision logged with full reasoning
4. **Paper trading safe** - No exchange API keys needed for testing
5. **Configurable risk** - All risk parameters externalized
6. **Extensible** - Easy to add new agents or replace components

## Disclaimer

> **This is a paper trading simulation for educational and research purposes.**
> The 260x return shown in the Instagram reel is statistically implausible and almost certainly cherry-picked or simulated. This system implements the *architecture*, not the claimed results. Always test thoroughly before considering any real capital deployment.

## License

MIT License - Feel free to use, modify, and distribute.