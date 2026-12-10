"""Domain models. Everything crossing a boundary is a validated Pydantic model."""
from __future__ import annotations

from datetime import date, datetime, timezone
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

OPEN_STAGES = ("Prospecting", "Qualification", "Proposal", "Negotiation")
CLOSED_STAGES = ("Closed Won", "Closed Lost")


class Deal(BaseModel):
    id: str
    name: str
    account: str
    owner: str
    stage: str
    amount: int
    close_date: date
    last_activity: date
    next_step: str | None = None

    @property
    def is_open(self) -> bool:
        return self.stage in OPEN_STAGES


class Note(BaseModel):
    id: str
    deal_id: str
    author: str
    created: date
    body: str  # UNTRUSTED: free text written by anyone


class Task(BaseModel):
    id: str
    deal_id: str
    owner: str
    subject: str
    body: str
    due_date: date
    created_by: str = "pipeline-copilot"


class ActionType(StrEnum):
    FOLLOWUP_TASK = "followup_task"
    CLOSE_DATE = "close_date"
    NEXT_STEP = "next_step"


class ActionStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    FAILED = "failed"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class FollowupPayload(_Strict):
    subject: str = Field(min_length=1, max_length=120)
    draft_message: str = Field(min_length=1, max_length=1000)
    due_date: date


class CloseDatePayload(_Strict):
    new_close_date: date


class NextStepPayload(_Strict):
    next_step: str = Field(min_length=1, max_length=300)


PAYLOAD_MODELS: dict[ActionType, type[_Strict]] = {
    ActionType.FOLLOWUP_TASK: FollowupPayload,
    ActionType.CLOSE_DATE: CloseDatePayload,
    ActionType.NEXT_STEP: NextStepPayload,
}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class ProposedAction(BaseModel):
    id: str
    type: ActionType
    deal_id: str
    payload: dict[str, Any]
    reason: str = Field(max_length=500)
    evidence: list[str] = Field(default_factory=list, max_length=5)
    status: ActionStatus = ActionStatus.PENDING
    run_id: str = ""
    created_at: datetime = Field(default_factory=utcnow)
    decided_at: datetime | None = None
