#!/usr/bin/env python3
"""
Simple runner for the 6-agent paper trading system.
Usage: python run.py [cli|dashboard|both]
"""
import asyncio
import sys
import os

# Add project root to path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from main import TradingSystem, run_cli, SystemConfig
from dashboard.server import create_dashboard_app
import uvicorn


async def run_cli_mode():
    """Run in CLI mode only."""
    config = SystemConfig.from_env()
    system = TradingSystem(config)

    # Setup signal handlers
    loop = asyncio.get_event_loop()

    def signal_handler():
        asyncio.create_task(system.stop())

    for sig in (getattr(sys, 'SIGINT', None), getattr(sys, 'SIGTERM', None)):
        if sig:
            try:
                loop.add_signal_handler(sig, signal_handler)
            except NotImplementedError:
                pass

    await system.initialize()
    await run_cli(system)


async def run_dashboard_mode():
    """Run dashboard server only (requires trading system to be running separately)."""
    # This would need a running trading system to connect to
    # For now, just show help
    print("Dashboard mode requires a running trading system.")
    print("Run 'python run.py both' to start both, or run main.py and dashboard separately.")


async def run_both_mode():
    """Run both trading system and dashboard in one process."""
    config = SystemConfig.from_env()
    system = TradingSystem(config)

    # Setup signal handlers
    loop = asyncio.get_event_loop()

    def signal_handler():
        asyncio.create_task(shutdown())

    for sig in (getattr(sys, 'SIGINT', None), getattr(sys, 'SIGTERM', None)):
        if sig:
            try:
                loop.add_signal_handler(sig, signal_handler)
            except NotImplementedError:
                pass

    await system.initialize()

    # Create dashboard app with trading system reference
    app = create_dashboard_app(system)

    # Run both
    # Start uvicorn in background
    config_uvicorn = uvicorn.Config(app, host="127.0.0.1", port=config.dashboard_port, log_level="info")
    server = uvicorn.Server(config_uvicorn)

    async def run_server():
        await server.serve()

    server_task = asyncio.create_task(run_server())

    print(f"\nDashboard available at http://localhost:{config.dashboard_port}")
    print("CLI commands: status, trades, positions, performance, quit")

    # Run CLI in main loop
    await run_cli(system)

    # Shutdown
    server.should_exit = True
    await server_task


async def shutdown():
    """Shutdown handler."""
    print("\nShutting down...")
    # The system stop is handled by run_cli


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "cli"

    if mode == "cli":
        asyncio.run(run_cli_mode())
    elif mode == "dashboard":
        asyncio.run(run_dashboard_mode())
    elif mode == "both":
        asyncio.run(run_both_mode())
    else:
        print(f"Unknown mode: {mode}")
        print("Usage: python run.py [cli|dashboard|both]")
        sys.exit(1)


if __name__ == "__main__":
    main()