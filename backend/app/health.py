"""Deterministic deal-health rules.

Code decides WHICH deals look risky (cheap, testable, explainable).
The model's job is to explain why and draft the follow-up.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from .models import Deal

STALE_DAYS_DEFAULT = 14


@dataclass(frozen=True)
class Health:
    deal_id: str
    days_since_activity: int
    days_to_close: int
    flags: tuple[str, ...]

    @property
    def at_risk(self) -> bool:
        return bool(self.flags)


def assess(deal: Deal, as_of: date, stale_days: int = STALE_DAYS_DEFAULT) -> Health:
    since = (as_of - deal.last_activity).days
    to_close = (deal.close_date - as_of).days
    flags: list[str] = []
    if since > stale_days:
        flags.append("stale_activity")
    if to_close < 0:
        flags.append("close_date_passed")
    if not deal.next_step:
        flags.append("no_next_step")
    if 0 <= to_close <= 14 and since > 7:
        flags.append("closing_soon_quiet")
    return Health(deal.id, since, to_close, tuple(flags))
