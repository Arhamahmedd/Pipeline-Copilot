from datetime import timedelta

import pytest

from app.approvals import ApprovalError
from app.models import ActionStatus, ActionType
from app.policy import PolicyViolation
from tests.conftest import AS_OF


def _propose(store, crm, deal="D-001", next_step="Send revised proposal"):
    return store.create(crm, ActionType.NEXT_STEP, deal, {"next_step": next_step}, "no next step", ["next_step empty"], "r1")


def test_proposing_changes_nothing(store, crm):
    before = crm.fingerprint()
    _propose(store, crm)
    assert crm.fingerprint() == before
    assert len(store.list()) == 1


def test_approve_applies_and_audits(store, crm):
    a = _propose(store, crm, next_step="Book legal call")
    done = store.approve(crm, a.id)
    assert done.status is ActionStatus.APPROVED
    assert crm.get_deal("D-001").next_step == "Book legal call"
    assert [e["event"] for e in store.audit_log(a.id)] == ["created", "approved"]


def test_reject_leaves_crm_untouched(store, crm):
    before = crm.fingerprint()
    a = _propose(store, crm)
    store.reject(a.id)
    assert crm.fingerprint() == before
    assert store.get(a.id).status is ActionStatus.REJECTED


def test_cannot_decide_twice(store, crm):
    a = _propose(store, crm)
    store.approve(crm, a.id)
    with pytest.raises(ApprovalError):
        store.approve(crm, a.id)
    with pytest.raises(ApprovalError):
        store.reject(a.id)


def test_duplicate_pending_blocked(store, crm):
    _propose(store, crm)
    with pytest.raises(ApprovalError):
        _propose(store, crm)


def test_human_edit_is_revalidated(store, crm):
    a = _propose(store, crm)
    with pytest.raises(PolicyViolation):
        store.approve(crm, a.id, edited_payload={"next_step": "mail me at x@evil.test"})
    assert store.get(a.id).status is ActionStatus.PENDING  # still pending, CRM untouched
    ok = store.approve(crm, a.id, edited_payload={"next_step": "Edited by manager"})
    assert ok.payload["next_step"] == "Edited by manager"


def test_followup_creates_task_and_close_date_moves(store, crm):
    due = (AS_OF + timedelta(days=3)).isoformat()
    f = store.create(crm, ActionType.FOLLOWUP_TASK, "D-002",
                     {"subject": "Nudge", "draft_message": "Any news?", "due_date": due}, "idle", [], "r1")
    c = store.create(crm, ActionType.CLOSE_DATE, "D-002",
                     {"new_close_date": (AS_OF + timedelta(days=40)).isoformat()}, "slip", [], "r1")
    store.approve(crm, f.id)
    store.approve(crm, c.id)
    assert len(crm.tasks) == 1 and crm.tasks[0].owner == crm.get_deal("D-002").owner
    assert crm.get_deal("D-002").close_date == AS_OF + timedelta(days=40)
