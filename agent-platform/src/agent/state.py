"""Agent state definition."""

from collections.abc import Sequence
from typing import Annotated

from langchain_core.messages import BaseMessage
from langgraph.graph.message import add_messages
from pydantic import BaseModel, Field

from src.tools.rag import KnowledgeBase


class AgentState(BaseModel):
    """State for the agent graph."""

    messages: Annotated[Sequence[BaseMessage], add_messages]
    knowledge_base: KnowledgeBase = "daily"
    skill_id: str | None = None
    auto_routed_skill: str | None = None
    skill_disclosure: str | None = None
    enable_web_search: bool = False
    model_preset_id: str | None = None
    memories_used: int = 0
    agent_id: str | None = None
    review_notes: str | None = None
    agent_step: str | None = None
    stage_outputs: dict[str, str] = Field(default_factory=dict)
    verification: dict | None = None
    revision_count: int = 0
    warnings: list[str] = Field(default_factory=list)
    current_step: int = Field(default=0, description="Current execution step")
    max_steps: int = Field(default=10, description="Maximum steps allowed")
    tool_calls: list[dict] = Field(default_factory=list, description="Tools to execute")
    tool_results: list[dict] = Field(default_factory=list, description="Tool execution results")
    require_approval: bool = False
    approval_decision: str | None = None
    approval_reason: str | None = None
    pending_approval_calls: list[dict] = Field(default_factory=list)
    resume_stage: str | None = None
    checkpoint_feedback: str | None = None
    final_answer: str | None = Field(default=None, description="Final answer to user")
    should_continue: bool = Field(default=True, description="Whether to continue execution")
