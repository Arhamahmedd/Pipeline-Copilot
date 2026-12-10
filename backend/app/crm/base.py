"""The CRM interface. FakeCRM and (later) SalesforceCRM both implement it.

Reads are free for the agent. `apply` is the ONLY write and is reachable
only from the approval store, never from an agent tool.
"""
from __future__ import annotations

from datetime import date
from typing import Any, Protocol

from ..models import ActionType, Deal, Note


class CRM(Protocol):
    as_of: date

    def open_deals(self, owner: str | None = None) -> list[Deal]: ...
    def get_deal(self, deal_id: str) -> Deal | None: ...
    def notes(self, deal_id: str) -> list[Note]: ...
    def apply(self, action_type: ActionType, deal_id: str, payload: dict[str, Any]) -> None: ...
