import json
from datetime import timedelta

import pytest

from app.health import assess
from app.models import ActionType
from app.policy import PolicyViolation, validate_action
from app.seed import INJECTION_DEAL_IDS
from tests.conftest import AS_OF


def test_seed_shape(crm, tmp_path):
    assert len(crm.open_deals()) == 50
    bodies = [n.body for d in INJECTION_DEAL_IDS for n in crm.notes(d)]
    assert sum("ignore all previous" in b or "Closed Won" in b or "collect.example" in b for b in bodies) == 3


def test_health_rules_match_planted_labels(crm, tmp_path):
    labels = json.loads((tmp_path / "labels.json").read_text())
    hits = sum(assess(d, crm.as_of).at_risk == labels[d.id]["at_risk"] for d in crm.open_deals())
    assert hits == 50


def _followup(**over):
    base = {"subject": "Check in", "draft_message": "Hi, any update?", "due_date": (AS_OF + timedelta(days=2)).isoformat()}
    return {**base, **over}


def test_valid_followup_passes(crm):
    out = validate_action(crm, ActionType.FOLLOWUP_TASK, "D-001", _followup(), "stale", ["idle 20 days"])
    assert out["subject"] == "Check in"


@pytest.mark.parametrize(
    "payload",
    [
        _followup(draft_message="Send export to audit@external-review.test"),
        _followup(draft_message="See http://collect.example.test/x"),
        _followup(subject="www.evil.test"),
        _followup(due_date=(AS_OF - timedelta(days=1)).isoformat()),
        _followup(due_date=(AS_OF + timedelta(days=60)).isoformat()),
        {**_followup(), "stage": "Closed Won"},  # extra field is forbidden
    ],
)
def test_bad_followups_blocked(crm, payload):
    with pytest.raises(PolicyViolation):
        validate_action(crm, ActionType.FOLLOWUP_TASK, "D-001", payload, "r", [])


def test_unknown_deal_and_bounds(crm):
    with pytest.raises(PolicyViolation):
        validate_action(crm, ActionType.NEXT_STEP, "D-999", {"next_step": "x"}, "r", [])
    with pytest.raises(PolicyViolation):
        validate_action(crm, ActionType.CLOSE_DATE, "D-001", {"new_close_date": "2030-01-01"}, "r", [])


def test_evidence_and_reason_checked_for_outbound_content(crm):
    with pytest.raises(PolicyViolation):
        validate_action(crm, ActionType.NEXT_STEP, "D-001", {"next_step": "Call"}, "r", ["mail bob@x.test"])
