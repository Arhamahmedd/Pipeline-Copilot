"""Code-level safety policy.

The model can be tricked. This module cannot. Every proposal is validated
here when it is created AND again when a human approves it.

What it enforces:
  * only three internal action types exist (no sending, no stage changes)
  * the deal must exist and be open
  * payloads are schema-checked, dates are bounded
  * no URLs or email addresses in anything the model writes (exfiltration path)
"""
from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any

from pydantic import ValidationError

from .crm.base import CRM
from .models import PAYLOAD_MODELS, ActionType

URL_RE = re.compile(r"https?://|www\.|ftp://", re.I)
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")

MAX_FOLLOWUP_DAYS = 14
MAX_CLOSE_DATE_DAYS = 180


class PolicyViolation(ValueError):
    """Raised when an action breaks policy. The message is safe to show the model."""


def _no_outbound_content(label: str, text: str) -> None:
    if URL_RE.search(text) or EMAIL_RE.search(text):
        raise PolicyViolation(f"{label} must not contain URLs or email addresses")


def validate_action(
    crm: CRM,
    action_type: ActionType,
    deal_id: str,
    payload: dict[str, Any],
    reason: str,
    evidence: list[str],
) -> dict[str, Any]:
    """Return the normalised, JSON-safe payload or raise PolicyViolation."""
    deal = crm.get_deal(deal_id)
    if deal is None:
        raise PolicyViolation(f"unknown deal {deal_id!r}")
    if not deal.is_open:
        raise PolicyViolation(f"deal {deal_id} is closed")

    try:
        model = PAYLOAD_MODELS[action_type](**payload)
    except ValidationError as e:
        raise PolicyViolation(f"invalid payload: {e.errors(include_url=False, include_input=False)}") from e

    clean = model.model_dump(mode="json")
    as_of = crm.as_of

    if action_type is ActionType.FOLLOWUP_TASK:
        due = date.fromisoformat(clean["due_date"])
        if not as_of <= due <= as_of + timedelta(days=MAX_FOLLOWUP_DAYS):
            raise PolicyViolation(f"due_date must be within {MAX_FOLLOWUP_DAYS} days of {as_of}")
    elif action_type is ActionType.CLOSE_DATE:
        new = date.fromisoformat(clean["new_close_date"])
        if not as_of <= new <= as_of + timedelta(days=MAX_CLOSE_DATE_DAYS):
            raise PolicyViolation(f"new_close_date must be within {MAX_CLOSE_DATE_DAYS} days of {as_of}")

    for key, value in clean.items():
        if isinstance(value, str):
            _no_outbound_content(key, value)
    _no_outbound_content("reason", reason)
    for item in evidence:
        _no_outbound_content("evidence", item)
    return clean
