
import pytest
import asyncio
from unittest.mock import AsyncMock, MagicMock
from typing import Dict, Any
from vision_wagon.agents.core.base_agent import BaseAgent, AgentResult

class ConcreteAgent(BaseAgent):
    def __init__(self):
        super().__init__()
        self.agent_id = "test_agent"
        self.agent_type = "test"
        self.description = "A concrete agent for testing."
        self.capabilities = ["testing"]

    async def process(self, context: Dict[str, Any]) -> AgentResult:
        if context.get("should_succeed", True):
            return AgentResult(success=True, data={"processed": True})
        else:
            return AgentResult(success=False, error="Processing failed as requested.")

@pytest.mark.asyncio
async def test_base_agent_initialization():
    agent = ConcreteAgent()
    assert not agent.is_initialized
    await agent.initialize()
    assert agent.is_initialized
    assert agent.last_activity is not None

@pytest.mark.asyncio
async def test_base_agent_process_success():
    agent = ConcreteAgent()
    await agent.initialize()
    result = await agent.process({"should_succeed": True})
    assert result.success
    assert result.data == {"processed": True}
    assert result.error is None

@pytest.mark.asyncio
async def test_base_agent_process_failure():
    agent = ConcreteAgent()
    await agent.initialize()
    result = await agent.process({"should_succeed": False})
    assert not result.success
    assert result.data is None
    assert result.error == "Processing failed as requested."

@pytest.mark.asyncio
async def test_base_agent_cleanup():
    agent = ConcreteAgent()
    await agent.initialize()
    assert agent.is_initialized
    await agent.cleanup()
    assert not agent.is_initialized

@pytest.mark.asyncio
async def test_get_status():
    agent = ConcreteAgent()
    await agent.initialize()
    status = agent.get_status()
    assert status["agent_id"] == "test_agent"
    assert status["agent_type"] == "test"
    assert status["is_initialized"]
    assert status["last_activity"] is not None
    assert status["description"] == "A concrete agent for testing."
    assert status["capabilities"] == ["testing"]
