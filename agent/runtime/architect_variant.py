"""Mutually exclusive changes to the thinking-enabled 4096 baseline."""
from enum import Enum


class ArchitectVariant(Enum):
    CHECK = "compact_check_v1"
    PLAN = "compact_plan_v1"
    EVIDENCE = "compact_evidence_v1"
    EXTRACTION = "plan_6144_v1"

    @property
    def plan_limit(self):
        return 6144 if self is ArchitectVariant.EXTRACTION else 4096

    def metadata(self):
        return dict(architect_variant=self.value, plan_max_output_tokens=self.plan_limit)
