from typing import Annotated, Optional
from pydantic import BaseModel, Field
from langchain_core.messages import AnyMessage
from langgraph.graph import add_messages
from agent.common.entities import ImplementationPlan
from agent.runtime.boundary import DurableBudgetState


class SoftwareArchitectState(DurableBudgetState):
    retry_plan: bool = Field(False, strict=True)
    hypothesis_attempts: int = Field(0, ge=0, strict=True)
    research_turns: int = Field(0, ge=0, strict=True)
    architect_research_policy: Optional[str] = Field(None, strict=True)
    research_next_step: Optional[str] = Field(None, description="The next research step to be conducted")
    implementation_plan: Optional[ImplementationPlan] = Field(None, description="The implementation plan to be executed")
    implementation_research_scratchpad: Annotated[list[AnyMessage], add_messages] = Field([], description="The scratchpad for implementation research")
    is_valid_research_step: Optional[bool] = Field(None, description="Whether the research step is valid")
