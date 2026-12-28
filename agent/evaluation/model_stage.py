"""Trusted synchronous call scope. Neither prompts nor HTTP fields select the stage."""
from contextvars import ContextVar
from dataclasses import dataclass

from agent.runtime.architect_variant import ArchitectVariant

EXTRACT = "extract_implementation_plan"
ARCHITECT_STAGES = ("plan_next_step", "check_research_step", "conduct_research", EXTRACT)


@dataclass(frozen=True, slots=True)
class ModelStage:
    name: str
    variant: ArchitectVariant | None

    def __post_init__(self):
        if self.name not in (*ARCHITECT_STAGES, "research", "edit"):
            raise ValueError("Unknown model stage")
        if self.variant is not None and type(self.variant) is not ArchitectVariant:
            raise ValueError("Unknown Architect experiment")

    @property
    def limit(self):
        return self.variant.plan_limit if self.variant and self.name == EXTRACT else 4096

    @property
    def label(self):
        return "architect" if not self.variant and self.name in ARCHITECT_STAGES else self.name

    def audit(self):
        return dict(stage=self.name, architect_variant=self.variant.value) if self.variant else {}

    def wrap(self, call):
        def invoke(values):
            token = current_stage.set(self)
            try:
                return call(values)
            finally:
                current_stage.reset(token)
        return invoke


current_stage: ContextVar[ModelStage | None] = ContextVar("r8_request_stage", default=None)
