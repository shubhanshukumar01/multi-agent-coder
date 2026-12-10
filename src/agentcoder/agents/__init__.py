"""Built-in agents. Importing this package registers them."""

from .base import (
    AGENT_REGISTRY,
    AgentContext,
    AgentError,
    AgentResult,
    BaseAgent,
    create_agent,
    load_custom_agents,
    register_agent,
)
from .code_search import CodeSearchAgent
from .coder import CoderAgent, parse_file_blocks
from .reviewer import ReviewerAgent
from .supervisor import SupervisorAgent
from .tester import TesterAgent

__all__ = [
    "AGENT_REGISTRY",
    "AgentContext",
    "AgentError",
    "AgentResult",
    "BaseAgent",
    "CodeSearchAgent",
    "CoderAgent",
    "ReviewerAgent",
    "SupervisorAgent",
    "TesterAgent",
    "create_agent",
    "load_custom_agents",
    "parse_file_blocks",
    "register_agent",
]
