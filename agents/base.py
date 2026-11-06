"""
Base agent class for the 6-agent trading system.
"""
from abc import ABC, abstractmethod
from typing import Any, Dict, List, Optional, Callable
from dataclasses import dataclass, field
from datetime import datetime
import asyncio
import logging
import uuid

from shared.models import AgentMessage


@dataclass
class AgentMetrics:
    """Metrics for agent performance tracking."""
    messages_processed: int = 0
    messages_sent: int = 0
    errors: int = 0
    last_activity: Optional[datetime] = None
    processing_time_ms: float = 0.0


class BaseAgent(ABC):
    """
    Base class for all trading agents.
    Provides message passing, metrics, and lifecycle management.
    """

    def __init__(
        self,
        name: str,
        message_bus: Optional["MessageBus"] = None,
        config: Optional[Any] = None,
    ):
        self.name = name
        self.message_bus = message_bus
        self.config = config
        self.logger = logging.getLogger(f"agent.{name}")
        self.metrics = AgentMetrics()
        self._running = False
        self._tasks: List[asyncio.Task] = []
        self._handlers: Dict[str, Callable] = {}

        # Register with message bus
        if self.message_bus:
            self.message_bus.register_agent(self)

    @abstractmethod
    async def initialize(self) -> None:
        """Initialize agent resources."""
        pass

    @abstractmethod
    async def process_message(self, message: AgentMessage) -> None:
        """Process an incoming message - calls registered handler if exists."""
        if message.message_type in self._handlers:
            handler = self._handlers[message.message_type]
            if asyncio.iscoroutinefunction(handler):
                await handler(message)
            else:
                handler(message)

    @abstractmethod
    async def shutdown(self) -> None:
        """Clean up agent resources."""
        pass

    def register_handler(self, message_type: str, handler: Callable) -> None:
        """Register a message handler."""
        self._handlers[message_type] = handler

    async def send_message(
        self,
        to_agent: str,
        message_type: str,
        payload: Dict[str, Any],
        correlation_id: Optional[str] = None,
    ) -> None:
        """Send a message to another agent via the message bus."""
        if not self.message_bus:
            self.logger.warning(f"No message bus configured, cannot send to {to_agent}")
            return

        message = AgentMessage(
            from_agent=self.name,
            to_agent=to_agent,
            message_type=message_type,
            payload=payload,
            correlation_id=correlation_id or str(uuid.uuid4())[:8],
        )
        await self.message_bus.send(message)
        self.metrics.messages_sent += 1

    async def broadcast(
        self,
        message_type: str,
        payload: Dict[str, Any],
        correlation_id: Optional[str] = None,
    ) -> None:
        """Broadcast a message to all agents."""
        if not self.message_bus:
            return

        message = AgentMessage(
            from_agent=self.name,
            to_agent="*",  # Broadcast
            message_type=message_type,
            payload=payload,
            correlation_id=correlation_id or str(uuid.uuid4())[:8],
        )
        await self.message_bus.broadcast(message)
        self.metrics.messages_sent += 1

    def _record_activity(self, processing_time_ms: float) -> None:
        """Record metrics for a processed message."""
        self.metrics.messages_processed += 1
        self.metrics.last_activity = datetime.utcnow()
        self.metrics.processing_time_ms = processing_time_ms

    def _record_error(self) -> None:
        """Record an error."""
        self.metrics.errors += 1

    async def start(self) -> None:
        """Start the agent."""
        if self._running:
            return
        self._running = True
        await self.initialize()
        self.logger.info(f"Agent {self.name} started")

    async def stop(self) -> None:
        """Stop the agent."""
        if not self._running:
            return
        self._running = False
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        await self.shutdown()
        self.logger.info(f"Agent {self.name} stopped")

    def get_metrics(self) -> Dict[str, Any]:
        """Get agent metrics."""
        return {
            "name": self.name,
            "messages_processed": self.metrics.messages_processed,
            "messages_sent": self.metrics.messages_sent,
            "errors": self.metrics.errors,
            "last_activity": (
                self.metrics.last_activity.isoformat()
                if self.metrics.last_activity
                else None
            ),
            "avg_processing_time_ms": self.metrics.processing_time_ms,
        }


class MessageBus:
    """
    Simple in-memory message bus for inter-agent communication.
    """

    def __init__(self):
        self._agents: Dict[str, BaseAgent] = {}
        self._subscribers: Dict[str, List[BaseAgent]] = {}
        self._message_log: List[AgentMessage] = []
        self._max_log_size = 1000

    def register_agent(self, agent: BaseAgent) -> None:
        """Register an agent with the bus."""
        self._agents[agent.name] = agent
        self.logger = logging.getLogger("message_bus")
        self.logger.info(f"Registered agent: {agent.name}")

    def subscribe(self, agent: BaseAgent, message_type: str) -> None:
        """Subscribe an agent to a message type."""
        if message_type not in self._subscribers:
            self._subscribers[message_type] = []
        if agent not in self._subscribers[message_type]:
            self._subscribers[message_type].append(agent)

    async def send(self, message: AgentMessage) -> None:
        """Send a message to a specific agent."""
        self._log_message(message)

        if message.to_agent == "*":
            await self.broadcast(message)
            return

        target = self._agents.get(message.to_agent)
        if target:
            try:
                await target.process_message(message)
            except Exception as e:
                target._record_error()
                self.logger.error(f"Error delivering to {message.to_agent}: {e}")
        else:
            self.logger.warning(f"Agent not found: {message.to_agent}")

    async def broadcast(self, message: AgentMessage) -> None:
        """Broadcast a message to all subscribers of the message type."""
        self._log_message(message)

        subscribers = self._subscribers.get(message.message_type, [])
        for agent in subscribers:
            if agent.name != message.from_agent:  # Don't send to sender
                try:
                    await agent.process_message(message)
                except Exception as e:
                    agent._record_error()
                    self.logger.error(f"Error broadcasting to {agent.name}: {e}")

    def _log_message(self, message: AgentMessage) -> None:
        """Log message for debugging."""
        self._message_log.append(message)
        if len(self._message_log) > self._max_log_size:
            self._message_log.pop(0)

    def get_recent_messages(self, limit: int = 100) -> List[AgentMessage]:
        """Get recent messages for debugging."""
        return self._message_log[-limit:]

    def get_agent_names(self) -> List[str]:
        """Get list of registered agent names."""
        return list(self._agents.keys())