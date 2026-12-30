"""
Scanner Agent - Detects new token pairs and volume spikes.
"""
import asyncio
import inspect
import random
import time
from datetime import datetime

from agents.base import BaseAgent
from shared.config import DEFAULT_CONFIG, ScannerConfig
from shared.models import (
    AgentMessage,
    ScanSignal,
    SignalType,
    TokenInfo,
    TokenPair,
    utcnow,
)


class MockDataProvider:
    """Provides mock token data for paper trading simulation."""

    # Popular Solana meme tokens for simulation
    MOCK_TOKENS = [
        {"symbol": "BONK", "name": "Bonk", "base_price": 0.000012},
        {"symbol": "WIF", "name": "dogwifhat", "base_price": 1.85},
        {"symbol": "POPCAT", "name": "Popcat", "base_price": 0.42},
        {"symbol": "MEW", "name": "cat in a dogs world", "base_price": 0.0038},
        {"symbol": "PONKE", "name": "Ponke", "base_price": 0.28},
        {"symbol": "MICHI", "name": "Michi", "base_price": 0.055},
        {"symbol": "SAMO", "name": "Samoyedcoin", "base_price": 0.0042},
        {"symbol": "MYRO", "name": "Myro", "base_price": 0.089},
        {"symbol": "BOME", "name": "Book of Meme", "base_price": 0.0067},
        {"symbol": "SLERF", "name": "Slerf", "base_price": 0.12},
        {"symbol": "HARAMBE", "name": "Harambe", "base_price": 0.000034},
        {"symbol": "CHILLGUY", "name": "Just a Chill Guy", "base_price": 0.00089},
        {"symbol": "SPX", "name": "SPX6900", "base_price": 0.45},
        {"symbol": "GIGA", "name": "Gigachad", "base_price": 0.023},
        {"symbol": "MOODENG", "name": "Moo Deng", "base_price": 0.00018},
    ]

    def __init__(self, config: ScannerConfig):
        self.config = config
        self._price_history: dict[str, list[float]] = {}
        self._volume_history: dict[str, list[float]] = {}
        self._last_update: dict[str, datetime] = {}
        self._base_volume: dict[str, float] = {}

    def get_token_pairs(self) -> list[TokenPair]:
        """Get list of token pairs to scan."""
        return [TokenPair(f"{t['symbol']}/USDC") for t in self.MOCK_TOKENS]

    def get_price(self, pair: str) -> float:
        """Latest simulated price. Unlike get_token_info, does not advance the simulation."""
        symbol = pair.split("/")[0]
        if symbol in self._price_history:
            return self._price_history[symbol][-1]
        for token in self.MOCK_TOKENS:
            if token["symbol"] == symbol:
                return token["base_price"]
        raise ValueError(f"Unknown token: {symbol}")

    def get_token_info(self, pair: TokenPair) -> TokenInfo:
        """Get current token info with simulated price movement."""
        symbol = pair.split("/")[0]
        token_data = next((t for t in self.MOCK_TOKENS if t["symbol"] == symbol), None)
        if not token_data:
            raise ValueError(f"Unknown token: {symbol}")

        base_price = token_data["base_price"]

        # Simulate price movement (random walk with momentum)
        if symbol not in self._price_history:
            self._price_history[symbol] = [base_price]
            self._base_volume[symbol] = random.uniform(50000, 500000)
            self._volume_history[symbol] = [self._base_volume[symbol]]
            self._last_update[symbol] = utcnow()

        # Update price with some volatility
        last_price = self._price_history[symbol][-1]
        change_pct = random.uniform(-0.08, 0.08)  # -8% to +8%
        new_price = max(last_price * (1 + change_pct), 0.000001)

        # Update volume with occasional spikes
        # (relative to a fixed base, so volume does not grow without bound)
        volume_change = random.uniform(0.5, 1.5)
        if random.random() < 0.1:  # 10% chance of volume spike
            volume_change = random.uniform(3.0, 10.0)
        new_volume = self._base_volume[symbol] * volume_change

        # Keep history limited
        self._price_history[symbol].append(new_price)
        self._volume_history[symbol].append(new_volume)
        if len(self._price_history[symbol]) > 100:
            self._price_history[symbol].pop(0)
            self._volume_history[symbol].pop(0)

        self._last_update[symbol] = utcnow()

        # Calculate 24h change
        price_24h_ago = self._price_history[symbol][0] if len(self._price_history[symbol]) > 1 else new_price
        price_change_24h = (new_price - price_24h_ago) / price_24h_ago * 100

        return TokenInfo(
            pair=pair,
            base_token=symbol,
            quote_token="USDC",
            price=new_price,
            volume_24h=new_volume,
            price_change_24h=price_change_24h,
            liquidity=new_volume * random.uniform(0.1, 0.3),
            market_cap=new_price * random.uniform(1e6, 1e9),
        )

    def calculate_momentum(self, symbol: str, lookback: int = 5) -> float:
        """Calculate price momentum over lookback periods."""
        if symbol not in self._price_history or len(self._price_history[symbol]) < 2:
            return 0.0

        prices = self._price_history[symbol]
        if len(prices) <= lookback:
            lookback = len(prices) - 1

        recent = prices[-lookback:]
        older = prices[-lookback*2:-lookback] if len(prices) >= lookback*2 else prices[:-lookback]

        if not older:
            return 0.0

        recent_avg = sum(recent) / len(recent)
        older_avg = sum(older) / len(older)

        return (recent_avg - older_avg) / older_avg


class ScannerAgent(BaseAgent):
    """
    Scanner Agent - Continuously scans for trading opportunities.
    Detects volume spikes and price momentum in token pairs.
    """

    def __init__(
        self,
        message_bus,
        config: ScannerConfig | None = None,
        data_provider: MockDataProvider | None = None,
    ):
        super().__init__("scanner", message_bus, config or DEFAULT_CONFIG.scanner)
        self.data_provider = data_provider or MockDataProvider(self.config)
        self._scan_task: asyncio.Task | None = None

    async def initialize(self) -> None:
        """Initialize scanner."""
        self.logger.info("Scanner agent initialized")
        self.logger.info(f"Monitoring {len(self.data_provider.get_token_pairs())} token pairs")

    async def process_message(self, message: AgentMessage) -> None:
        """Process incoming messages."""
        start_time = time.time()

        try:
            # First check for registered handlers (base class mechanism)
            if message.message_type in self._handlers:
                handler = self._handlers[message.message_type]
                if inspect.iscoroutinefunction(handler):
                    await handler(message)
                else:
                    handler(message)

            # Then check for built-in message types
            if message.message_type == "scan_request":
                await self._perform_scan()
            elif message.message_type == "get_pairs":
                await self._send_pairs(message.from_agent, message.correlation_id)
            elif message.message_type == "get_token_info":
                pair = message.payload.get("pair")
                if pair:
                    await self._send_token_info(message.from_agent, pair, message.correlation_id)

        except Exception as e:
            self.logger.error(f"Error processing message: {e}")
            self._record_error()
        finally:
            self._record_activity((time.time() - start_time) * 1000)

    async def _perform_scan(self) -> None:
        """Perform a full scan of all token pairs."""
        signals = []

        for pair in self.data_provider.get_token_pairs():
            try:
                token_info = self.data_provider.get_token_info(pair)
                signal = self._analyze_token(token_info)

                if signal:
                    signals.append(signal)
                    # Send signal to rug checker
                    await self.send_message(
                        to_agent="rug_checker",
                        message_type="scan_signal",
                        payload={"signal": signal.__dict__},
                    )

            except Exception as e:
                self.logger.error(f"Error scanning {pair}: {e}")

        self.logger.debug(f"Scan complete: {len(signals)} signals generated")

    def _analyze_token(self, token_info: TokenInfo) -> ScanSignal | None:
        """Analyze a token for trading signals."""
        symbol = token_info.base_token
        volume_spike = token_info.volume_24h / max(
            sum(self.data_provider._volume_history.get(symbol, [1])) / max(len(self.data_provider._volume_history.get(symbol, [1])), 1),
            1
        )

        # Calculate momentum
        momentum = self.data_provider.calculate_momentum(symbol)

        # Check criteria
        if volume_spike < self.config.min_volume_spike_ratio:
            return None

        if abs(momentum) < self.config.min_price_momentum:
            return None

        if token_info.liquidity < self.config.min_liquidity_usd:
            return None

        # Determine signal type
        signal_type = SignalType.BUY if momentum > 0 else SignalType.SELL

        # Calculate confidence based on volume spike and momentum
        volume_confidence = min(volume_spike / 10.0, 1.0)
        momentum_confidence = min(abs(momentum) / 0.1, 1.0)
        confidence = (volume_confidence + momentum_confidence) / 2

        return ScanSignal(
            pair=token_info.pair,
            signal_type=signal_type,
            confidence=confidence,
            volume_spike_ratio=volume_spike,
            price_momentum=momentum,
            metadata={
                "price": token_info.price,
                "volume_24h": token_info.volume_24h,
                "liquidity": token_info.liquidity,
                "price_change_24h": token_info.price_change_24h,
            }
        )

    async def _send_pairs(self, to_agent: str, correlation_id: str | None) -> None:
        """Send list of monitored pairs."""
        pairs = [str(p) for p in self.data_provider.get_token_pairs()]
        await self.send_message(
            to_agent=to_agent,
            message_type="pairs_list",
            payload={"pairs": pairs},
            correlation_id=correlation_id,
        )

    async def _send_token_info(self, to_agent: str, pair: TokenPair, correlation_id: str | None) -> None:
        """Send token info for a specific pair."""
        token_info = self.data_provider.get_token_info(pair)
        await self.send_message(
            to_agent=to_agent,
            message_type="token_info",
            payload={"token_info": token_info.__dict__},
            correlation_id=correlation_id,
        )

    async def start_scanning(self) -> None:
        """Start continuous scanning loop."""
        if self._scan_task:
            return

        async def scan_loop():
            while self._running:
                await self._perform_scan()
                await asyncio.sleep(self.config.scan_interval_seconds)

        self._scan_task = asyncio.create_task(scan_loop())
        self.logger.info(f"Started scanning every {self.config.scan_interval_seconds}s")

    async def stop_scanning(self) -> None:
        """Stop continuous scanning."""
        if self._scan_task:
            self._scan_task.cancel()
            try:
                await self._scan_task
            except asyncio.CancelledError:
                pass
            self._scan_task = None
            self.logger.info("Stopped scanning")

    async def shutdown(self) -> None:
        """Shutdown scanner."""
        await self.stop_scanning()
        self.logger.info("Scanner agent shutdown complete")
