"""
Dashboard server for the 6-agent paper trading system.
Provides real-time WebSocket updates and REST API.
"""
import asyncio
import json
import logging
from datetime import datetime
from typing import Dict, Any, Optional, Set
from contextlib import asynccontextmanager

from fastapi import FastAPI, WebSocket, WebSocketDisconnect, HTTPException
from fastapi.staticfiles import StaticFiles
from fastapi.responses import HTMLResponse, FileResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from agents import MessageBus
from shared.config import DEFAULT_CONFIG


logger = logging.getLogger("dashboard")


class ConnectionManager:
    """Manages WebSocket connections for real-time updates."""

    def __init__(self):
        self.active_connections: Set[WebSocket] = set()

    async def connect(self, websocket: WebSocket):
        await websocket.accept()
        self.active_connections.add(websocket)
        logger.info(f"Client connected. Total: {len(self.active_connections)}")

    def disconnect(self, websocket: WebSocket):
        self.active_connections.discard(websocket)
        logger.info(f"Client disconnected. Total: {len(self.active_connections)}")

    async def broadcast(self, message: Dict[str, Any]):
        """Broadcast message to all connected clients."""
        if not self.active_connections:
            return

        data = json.dumps(message)
        disconnected = set()

        for connection in self.active_connections:
            try:
                await connection.send_text(data)
            except Exception:
                disconnected.add(connection)

        # Clean up disconnected
        for conn in disconnected:
            self.active_connections.discard(conn)


class TradingSystemAPI:
    """REST API and WebSocket interface for the trading system."""

    def __init__(self, trading_system=None):
        self.trading_system = trading_system
        self.manager = ConnectionManager()
        self._update_task: Optional[asyncio.Task] = None

    def set_trading_system(self, system):
        self.trading_system = system

    async def start_updates(self):
        """Start periodic updates to WebSocket clients."""
        if self._update_task:
            return

        async def update_loop():
            while True:
                await asyncio.sleep(2)  # Update every 2 seconds
                if self.trading_system and self.trading_system._running:
                    await self._broadcast_update()

        self._update_task = asyncio.create_task(update_loop())

    async def stop_updates(self):
        """Stop periodic updates."""
        if self._update_task:
            self._update_task.cancel()
            try:
                await self._update_task
            except asyncio.CancelledError:
                pass
            self._update_task = None

    async def _broadcast_update(self):
        """Broadcast current system state to all clients."""
        if not self.trading_system:
            return

        try:
            status = await self.trading_system.get_status()
            await self.manager.broadcast({
                "type": "status_update",
                "timestamp": datetime.utcnow().isoformat(),
                "data": status,
            })
        except Exception as e:
            logger.error(f"Error broadcasting update: {e}")


# Global API instance
api = TradingSystemAPI()


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan manager."""
    await api.start_updates()
    yield
    await api.stop_updates()


app = FastAPI(
    title="6-Agent Paper Trading Dashboard",
    description="Real-time dashboard for the 6-agent paper trading system",
    version="1.0.0",
    lifespan=lifespan,
)

# CORS for development
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Mount static files
import os
static_dir = os.path.join(os.path.dirname(__file__), "static")
if os.path.exists(static_dir):
    app.mount("/static", StaticFiles(directory=static_dir), name="static")


# Pydantic models
class EquityResponse(BaseModel):
    total_equity_usd: float
    cash_usd: float
    positions_value_usd: float
    unrealized_pnl_usd: float
    realized_pnl_usd: float
    total_return_pct: float
    max_drawdown_pct: float
    sharpe_ratio: float
    win_rate_pct: float
    total_trades: int
    open_positions: int


class TradeResponse(BaseModel):
    id: str
    pair: str
    side: str
    entry_price: float
    exit_price: Optional[float]
    size_usd: float
    pnl_usd: float
    pnl_pct: float
    hold_time_seconds: float
    entry_time: str
    exit_time: Optional[str]
    reasoning: str


class PositionResponse(BaseModel):
    pair: str
    side: str
    size_usd: float
    size_tokens: float
    entry_price: float
    current_price: float
    unrealized_pnl_usd: float


# REST API Endpoints
@app.get("/api/health")
async def health_check():
    """Health check endpoint."""
    return {"status": "healthy", "timestamp": datetime.utcnow().isoformat()}


@app.get("/api/status")
async def get_status():
    """Get overall system status."""
    if not api.trading_system:
        raise HTTPException(status_code=503, detail="Trading system not initialized")

    return await api.trading_system.get_status()


@app.get("/api/equity", response_model=EquityResponse)
async def get_equity():
    """Get current equity snapshot."""
    if not api.trading_system or not api.trading_system.equity_tracker:
        raise HTTPException(status_code=503, detail="Equity tracker not available")

    equity_data = await api.trading_system._get_current_equity()
    return equity_data


@app.get("/api/equity/history")
async def get_equity_history(limit: int = 500):
    """Get equity history."""
    if not api.trading_system or not api.trading_system.equity_tracker:
        raise HTTPException(status_code=503, detail="Equity tracker not available")

    history = api.trading_system.equity_tracker._equity_history[-limit:]
    return {
        "history": [
            {
                "timestamp": s.timestamp.isoformat(),
                "total_equity_usd": s.total_equity_usd,
                "cash_usd": s.cash_usd,
                "positions_value_usd": s.positions_value_usd,
                "unrealized_pnl_usd": s.unrealized_pnl_usd,
                "realized_pnl_usd": s.realized_pnl_usd,
                "drawdown_pct": s.max_drawdown_pct,
            }
            for s in history
        ]
    }


@app.get("/api/trades")
async def get_trades(limit: int = 100):
    """Get recent trades."""
    if not api.trading_system or not api.trading_system.trade_logger:
        raise HTTPException(status_code=503, detail="Trade logger not available")

    trades = api.trading_system.trade_logger._trades[-limit:]
    return {
        "trades": [
            {
                "id": t.id,
                "pair": str(t.pair),
                "side": t.side.value,
                "entry_price": t.entry_price,
                "exit_price": t.exit_price,
                "size_usd": t.size_usd,
                "pnl_usd": t.pnl_usd,
                "pnl_pct": t.pnl_pct,
                "hold_time_seconds": t.hold_time_seconds,
                "entry_time": t.entry_time.isoformat(),
                "exit_time": t.exit_time.isoformat() if t.exit_time else None,
                "reasoning": t.reasoning,
            }
            for t in trades
        ]
    }


@app.get("/api/positions")
async def get_positions():
    """Get open positions."""
    if not api.trading_system or not api.trading_system.equity_tracker:
        raise HTTPException(status_code=503, detail="Equity tracker not available")

    positions = []
    for pair, pos in api.trading_system.equity_tracker._positions.items():
        current_price = await api.trading_system._get_price(pair)
        if current_price:
            current_value = pos["size_tokens"] * current_price
            unrealized = current_value - pos["size_usd"]
            positions.append({
                "pair": pair,
                "side": pos["side"],
                "size_usd": pos["size_usd"],
                "size_tokens": pos["size_tokens"],
                "entry_price": pos["entry_price"],
                "current_price": current_price,
                "unrealized_pnl_usd": unrealized,
            })

    return {"positions": positions}


@app.get("/api/performance")
async def get_performance():
    """Get performance metrics."""
    if not api.trading_system or not api.trading_system.equity_tracker:
        raise HTTPException(status_code=503, detail="Equity tracker not available")

    tracker = api.trading_system.equity_tracker
    completed = [t for t in tracker._trade_history if t.exit_time is not None]

    if not completed:
        return {"message": "No completed trades yet"}

    winning = [t for t in completed if t.pnl_usd > 0]
    losing = [t for t in completed if t.pnl_usd <= 0]

    import statistics
    avg_win = statistics.mean([t.pnl_usd for t in winning]) if winning else 0
    avg_loss = statistics.mean([t.pnl_usd for t in losing]) if losing else 0
    profit_factor = abs(avg_win / avg_loss) if avg_loss != 0 else 0

    latest = tracker._equity_history[-1] if tracker._equity_history else None

    return {
        "total_trades": len(completed),
        "winning_trades": len(winning),
        "losing_trades": len(losing),
        "win_rate_pct": len(winning) / len(completed) * 100,
        "total_pnl_usd": sum(t.pnl_usd for t in completed),
        "avg_win_usd": avg_win,
        "avg_loss_usd": avg_loss,
        "profit_factor": profit_factor,
        "max_drawdown_pct": latest.max_drawdown_pct if latest else 0,
        "sharpe_ratio": latest.sharpe_ratio if latest else 0,
        "realized_pnl_usd": latest.realized_pnl_usd if latest else 0,
        "unrealized_pnl_usd": latest.unrealized_pnl_usd if latest else 0,
    }


@app.get("/api/agents")
async def get_agents():
    """Get agent metrics."""
    if not api.trading_system:
        raise HTTPException(status_code=503, detail="Trading system not initialized")

    return {
        "agents": {
            "scanner": api.trading_system.scanner.get_metrics() if api.trading_system.scanner else None,
            "rug_checker": api.trading_system.rug_checker.get_metrics() if api.trading_system.rug_checker else None,
            "position_sizer": api.trading_system.position_sizer.get_metrics() if api.trading_system.position_sizer else None,
            "executor": api.trading_system.executor.get_metrics() if api.trading_system.executor else None,
            "trade_logger": api.trading_system.trade_logger.get_metrics() if api.trading_system.trade_logger else None,
            "equity_tracker": api.trading_system.equity_tracker.get_metrics() if api.trading_system.equity_tracker else None,
        }
    }


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    """WebSocket endpoint for real-time updates."""
    await api.manager.connect(websocket)
    try:
        # Send initial state
        if api.trading_system:
            status = await api.trading_system.get_status()
            await websocket.send_text(json.dumps({
                "type": "initial_state",
                "timestamp": datetime.utcnow().isoformat(),
                "data": status,
            }))

        # Keep connection alive
        while True:
            data = await websocket.receive_text()
            # Echo back for ping/pong
            await websocket.send_text(json.dumps({"type": "pong", "data": data}))
    except WebSocketDisconnect:
        api.manager.disconnect(websocket)
    except Exception as e:
        logger.error(f"WebSocket error: {e}")
        api.manager.disconnect(websocket)


# Frontend
@app.get("/")
async def root():
    """Serve the dashboard HTML."""
    return FileResponse(os.path.join(static_dir, "index.html"))


def create_dashboard_app(trading_system=None) -> FastAPI:
    """Create dashboard app with trading system reference."""
    api.set_trading_system(trading_system)
    return app


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("dashboard.server:app", host="127.0.0.1", port=8080, reload=True)