#!/usr/bin/env python3
"""
Runner for the 6-agent paper trading system.
Usage: python run.py [cli|dashboard|both]

  cli        trading system with the interactive prompt (default)
  dashboard  trading system with the web dashboard, no prompt (Ctrl+C to stop)
  both       trading system with the prompt and the web dashboard
"""
import asyncio
import sys

import uvicorn

from dashboard.server import create_dashboard_app
from main import SystemConfig, TradingSystem, run_cli


async def run(mode: str) -> None:
    config = SystemConfig.from_env()
    system = TradingSystem(config)
    await system.initialize()

    try:
        if mode == "cli":
            await run_cli(system)
            return

        server = uvicorn.Server(uvicorn.Config(
            create_dashboard_app(system),
            host="127.0.0.1",
            port=config.dashboard_port,
            log_level="info",
        ))
        print(f"\nDashboard: http://localhost:{config.dashboard_port}")

        if mode == "dashboard":
            await server.serve()
        else:
            server_task = asyncio.create_task(server.serve())
            await run_cli(system)
            server.should_exit = True
            await server_task
    finally:
        await system.stop()


def main() -> None:
    mode = sys.argv[1] if len(sys.argv) > 1 else "cli"
    if mode not in ("cli", "dashboard", "both"):
        print(f"Unknown mode: {mode}")
        print("Usage: python run.py [cli|dashboard|both]")
        sys.exit(1)

    try:
        asyncio.run(run(mode))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
