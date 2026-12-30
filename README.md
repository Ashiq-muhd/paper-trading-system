# 6-Agent Paper Trading System

[![CI](https://github.com/Ashiq-muhd/paper-trading-system/actions/workflows/ci.yml/badge.svg)](https://github.com/Ashiq-muhd/paper-trading-system/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

A small, readable Python project for learning how an event-driven trading system fits together.
Six agents pass messages to each other to find, vet, size, execute, log and value simulated trades.

```
Scanner → Rug Checker → Position Sizer → Executor → Trade Logger → Equity Tracker
```

**Everything is simulated.** Prices are a random walk, the rug checks are mock data, and there is no
code that can place a real order. Results say nothing about how a strategy would perform in a real market.

## Quick start

Requires Python 3.10 or newer. No API keys needed.

```bash
git clone https://github.com/Ashiq-muhd/paper-trading-system.git
cd paper-trading-system
pip install -r requirements.txt
python run.py both
```

Then open http://localhost:8080. The dashboard only listens on your own machine.

| Command | What it runs |
|---|---|
| `python run.py cli` | Interactive prompt only |
| `python run.py dashboard` | Web dashboard only (Ctrl+C to stop) |
| `python run.py both` | Both |

Prompt commands: `status`, `trades`, `positions`, `performance`, `quit`.

## The agents

| Agent | What it does |
|---|---|
| **Scanner** | Looks for volume spikes combined with price momentum |
| **Rug Checker** | Scores tokens on honeypot, mintable, freezable, liquidity-lock and ownership checks |
| **Position Sizer** | Takes the smaller of a fixed fraction of equity and a capped Kelly size |
| **Executor** | Simulates fills with latency, slippage, fees and partial entries |
| **Trade Logger** | Appends every trade and the reasoning behind it to `data/trades.jsonl` |
| **Equity Tracker** | Tracks cash, positions, P&L, drawdown and Sharpe ratio, and triggers exits |

### Trading rules

- Long only, with at most one open position per token and 10 overall.
- A position closes on a sell signal, a 10% stop-loss or a 20% take-profit. Exits always fill in full.
- Stop-loss and take-profit are checked every 10 seconds, so a fill can land past the threshold.

### Known limitations

- State is in memory. Restarting starts a new portfolio; only the trade log is kept.
- The Sharpe ratio is annualized from seconds-apart snapshots, so treat it as a demo figure.
- The position sizer derives its win probability from signal confidence, not from past results.

## Configuration

Set `INITIAL_EQUITY` to change the starting balance (default `44.82`).
All other settings, including thresholds, sizing, fees, slippage and exits, are in [`shared/config.py`](shared/config.py).

## Extending it

Each external dependency sits behind a small class you can replace:

| To add | Replace | In |
|---|---|---|
| Real market data | `MockDataProvider` | `agents/scanner.py` |
| Real token checks | `MockRugChecker` | `agents/rug_checker.py` |
| A different fill model | `MockExecutor` | `agents/executor.py` |

The executor must read prices from the same source as the scanner. `main.py` shows the wiring.

## REST API

With the dashboard running, interactive docs are at http://localhost:8080/docs.
Live updates are sent over a WebSocket at `/ws`.

## Contributing

Contributions are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md).

## Disclaimer

For education and research only. This is not financial advice.
The six-agent design was inspired by an Instagram reel; this project does not reproduce or endorse the returns it claimed.

## License

[MIT](LICENSE)
