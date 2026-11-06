"""
Rug Checker Agent - Screens suspicious tokens for rug pull risks.
"""
import asyncio
import random
import time
from typing import Dict, Any, Optional
import logging

from agents.base import BaseAgent
from shared.models import (
    ScanSignal, RugCheckResult, TokenPair, RiskLevel, AgentMessage
)
from shared.config import RugCheckerConfig, DEFAULT_CONFIG


class MockRugChecker:
    """Mock rug check provider for simulation."""

    # Known "safe" tokens (lower risk)
    SAFE_TOKENS = {"BONK", "WIF", "POPCAT", "MEW", "PONKE", "SAMO"}

    # Known risky tokens (higher risk)
    RISKY_TOKENS = {"HARAMBE", "CHILLGUY", "SLERF", "BOME"}

    def __init__(self, config: RugCheckerConfig):
        self.config = config
        self._check_cache: Dict[str, RugCheckResult] = {}

    async def check_token(self, pair: TokenPair) -> RugCheckResult:
        """Perform rug check on a token pair."""
        symbol = pair.split("/")[0]

        # Return cached result if available
        if symbol in self._check_cache:
            return self._check_cache[symbol]

        # Deterministic checks for known tokens
        if symbol in self.SAFE_TOKENS:
            checks = {
                "honeypot": True,
                "mintable": False,
                "freezable": False,
                "liquidity_locked": True,
                "ownership_renounced": True,
            }
            risk_factors = []
            base_risk = 0.0
        elif symbol in self.RISKY_TOKENS:
            # Risky tokens fail multiple checks deterministically
            checks = {
                "honeypot": True,  # Not a honeypot
                "mintable": True,  # Mintable supply
                "freezable": True,  # Freezable accounts
                "liquidity_locked": False,  # Unlocked liquidity
                "ownership_renounced": False,  # Ownership not renounced
            }
            risk_factors = ["mintable_supply", "freezable_accounts", "unlocked_liquidity", "ownership_not_renounced"]
            base_risk = 0.8  # 4 out of 5 failed checks = 0.8
        else:
            # Simulate various checks for unknown tokens
            checks = {}
            risk_factors = []

            # Honeypot check
            is_honeypot = random.random() < 0.3
            checks["honeypot"] = not is_honeypot
            if is_honeypot:
                risk_factors.append("honeypot_detected")

            # Mintable check
            is_mintable = random.random() < 0.4
            checks["mintable"] = not is_mintable
            if is_mintable:
                risk_factors.append("mintable_supply")

            # Freezable check
            is_freezable = random.random() < 0.3
            checks["freezable"] = not is_freezable
            if is_freezable:
                risk_factors.append("freezable_accounts")

            # Liquidity locked check
            liquidity_locked = random.random() < 0.7
            checks["liquidity_locked"] = liquidity_locked
            if not liquidity_locked:
                risk_factors.append("unlocked_liquidity")

            # Ownership renounced check
            ownership_renounced = random.random() < 0.6
            checks["ownership_renounced"] = ownership_renounced
            if not ownership_renounced:
                risk_factors.append("ownership_not_renounced")

            # Calculate risk score (0.0 = safe, 1.0 = very risky)
            failed_checks = sum(1 for v in checks.values() if not v)
            total_checks = len(checks)
            base_risk = failed_checks / total_checks

        # Adjust for known tokens
        if symbol in self.SAFE_TOKENS:
            base_risk *= 0.3
        elif symbol in self.RISKY_TOKENS:
            base_risk = min(base_risk * 1.5, 0.9)

        risk_score = base_risk

        # Determine risk level
        if risk_score < 0.15:
            risk_level = RiskLevel.LOW
        elif risk_score < 0.35:
            risk_level = RiskLevel.MEDIUM
        elif risk_score < 0.6:
            risk_level = RiskLevel.HIGH
        else:
            risk_level = RiskLevel.CRITICAL

        is_safe = risk_score <= self.config.max_risk_score

        result = RugCheckResult(
            pair=pair,
            is_safe=is_safe,
            risk_level=risk_level,
            checks=checks,
            risk_score=risk_score,
            details={
                "risk_factors": risk_factors,
                "passed_checks": sum(1 for v in checks.values() if v),
                "total_checks": len(checks),
            },
        )

        # Cache result
        self._check_cache[symbol] = result
        return result


class RugCheckerAgent(BaseAgent):
    """
    Rug Checker Agent - Screens tokens for rug pull and scam risks.
    Performs multiple safety checks before allowing trades.
    """

    def __init__(
        self,
        message_bus,
        config: Optional[RugCheckerConfig] = None,
        rug_checker: Optional[MockRugChecker] = None,
    ):
        super().__init__("rug_checker", message_bus, config or DEFAULT_CONFIG.rug_checker)
        self.rug_checker = rug_checker or MockRugChecker(self.config)

    async def initialize(self) -> None:
        """Initialize rug checker."""
        self.logger.info("Rug Checker agent initialized")
        self.logger.info(f"Max risk score: {self.config.max_risk_score}")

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
            if message.message_type == "scan_signal":
                await self._handle_scan_signal(message)
            elif message.message_type == "rug_check_request":
                await self._handle_rug_check_request(message)

        except Exception as e:
            self.logger.error(f"Error processing message: {e}")
            self._record_error()
        finally:
            self._record_activity((time.time() - start_time) * 1000)

    async def _handle_scan_signal(self, message: AgentMessage) -> None:
        """Handle a scan signal from the scanner."""
        signal_data = message.payload.get("signal")
        if not signal_data:
            self.logger.warning("Received scan_signal without signal data")
            return

        # Reconstruct ScanSignal
        signal = ScanSignal(**signal_data)

        self.logger.info(f"Checking {signal.pair} (confidence: {signal.confidence:.2f})")

        # Perform rug check
        result = await self.rug_checker.check_token(signal.pair)

        # Send result to position sizer
        await self.send_message(
            to_agent="position_sizer",
            message_type="rug_check_result",
            payload={
                "signal": signal.__dict__,
                "rug_check": result.__dict__,
            },
            correlation_id=message.correlation_id,
        )

        # Log result
        status = "✅ SAFE" if result.is_safe else "❌ REJECTED"
        self.logger.info(f"{signal.pair}: {status} (risk: {result.risk_score:.2f}, level: {result.risk_level.value})")

    async def _handle_rug_check_request(self, message: AgentMessage) -> None:
        """Handle a direct rug check request."""
        pair = message.payload.get("pair")
        if not pair:
            return

        result = await self.rug_checker.check_token(pair)

        await self.send_message(
            to_agent=message.from_agent,
            message_type="rug_check_response",
            payload={"result": result.__dict__},
            correlation_id=message.correlation_id,
        )

    async def shutdown(self) -> None:
        """Shutdown rug checker."""
        self.logger.info("Rug Checker agent shutdown complete")