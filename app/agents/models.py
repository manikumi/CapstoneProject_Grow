"""Typed messages passed between the coordinator and the agents."""
from typing import Literal

from pydantic import BaseModel, Field

Intent = Literal["scheme_fact", "process_help", "concept", "advice", "comparison", "performance",
                 "out_of_scope"]

FIELDS = ["expense_ratio", "exit_load", "min_sip", "min_lumpsum", "min_additional", "lock_in_months",
          "riskometer", "benchmark", "fund_manager", "launch_date", "aum_crore", "stamp_duty", "registrar",
          "category", "sub_category", "plan", "fund_house"]


class RouteDecision(BaseModel):
    intent: Intent
    scheme_mentions: list[str] = Field(default_factory=list, max_length=5)
    fields: list[str] = Field(default_factory=list, max_length=8)
    route: Literal["rag", "refuse", "not_covered"]
    routing_note: str = Field(default="", max_length=300)


class EvidenceItem(BaseModel):
    claim: str
    quote: str


class Draft(BaseModel):
    status: Literal["answered", "not_covered", "needs_clarification"]
    sentences: list[str] = Field(default_factory=list, max_length=4)
    source_id: str | None = None
    evidence: list[EvidenceItem] = Field(default_factory=list, max_length=6)
    searched: list[str] = Field(default_factory=list, max_length=6)


class Verdict(BaseModel):
    passed: bool
    flags: list[Literal["advice", "unsupported_claim", "comparison", "compliance", "other"]] = Field(
        default_factory=list)
    reason: str = Field(default="", max_length=400)
