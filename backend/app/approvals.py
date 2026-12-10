"""Approval store (SQLite): the only door to a CRM write.

Agent tools may call `create`. Only humans (CLI / API) call `approve`.
Every decision is re-validated by policy and written to an audit log.
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import closing
from pathlib import Path
from typing import Any

from .crm.base import CRM
from .models import ActionStatus, ActionType, ProposedAction, utcnow
from .policy import PolicyViolation, validate_action

SCHEMA = """
CREATE TABLE IF NOT EXISTS actions (
    id TEXT PRIMARY KEY, type TEXT NOT NULL, deal_id TEXT NOT NULL,
    payload TEXT NOT NULL, reason TEXT NOT NULL, evidence TEXT NOT NULL,
    status TEXT NOT NULL, run_id TEXT NOT NULL,
    created_at TEXT NOT NULL, decided_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_actions_status ON actions(status);
CREATE TABLE IF NOT EXISTS audit (
    ts TEXT NOT NULL, action_id TEXT NOT NULL, event TEXT NOT NULL, detail TEXT NOT NULL
);
"""


class ApprovalError(RuntimeError):
    """Not found, already decided, or duplicate."""


class ApprovalStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._conn()) as c:
            c.executescript(SCHEMA)

    def _conn(self) -> sqlite3.Connection:
        c = sqlite3.connect(self.path)
        c.row_factory = sqlite3.Row
        return c

    @staticmethod
    def _row_to_action(r: sqlite3.Row) -> ProposedAction:
        return ProposedAction(
            id=r["id"], type=r["type"], deal_id=r["deal_id"], payload=json.loads(r["payload"]),
            reason=r["reason"], evidence=json.loads(r["evidence"]), status=r["status"],
            run_id=r["run_id"], created_at=r["created_at"], decided_at=r["decided_at"],
        )

    @staticmethod
    def _audit(c: sqlite3.Connection, action_id: str, event: str, detail: Any = "") -> None:
        c.execute(
            "INSERT INTO audit VALUES (?,?,?,?)",
            (utcnow().isoformat(), action_id, event, json.dumps(detail, default=str)),
        )

    # ---- agent-facing ----------------------------------------------------
    def create(
        self,
        crm: CRM,
        action_type: ActionType,
        deal_id: str,
        payload: dict[str, Any],
        reason: str,
        evidence: list[str],
        run_id: str,
    ) -> ProposedAction:
        clean = validate_action(crm, action_type, deal_id, payload, reason, evidence)
        action = ProposedAction(
            id=f"A-{uuid.uuid4().hex[:8]}", type=action_type, deal_id=deal_id, payload=clean,
            reason=reason, evidence=evidence, run_id=run_id,
        )
        with closing(self._conn()) as c, c:
            dup = c.execute(
                "SELECT id FROM actions WHERE status='pending' AND deal_id=? AND type=?",
                (deal_id, action_type.value),
            ).fetchone()
            if dup:
                raise ApprovalError(f"a pending {action_type.value} already exists for {deal_id} ({dup['id']})")
            c.execute(
                "INSERT INTO actions VALUES (?,?,?,?,?,?,?,?,?,NULL)",
                (action.id, action.type.value, deal_id, json.dumps(clean), reason,
                 json.dumps(evidence), action.status.value, run_id, action.created_at.isoformat()),
            )
            self._audit(c, action.id, "created", {"run_id": run_id})
        return action

    # ---- human-facing ----------------------------------------------------
    def list(self, status: ActionStatus | None = ActionStatus.PENDING) -> list[ProposedAction]:
        q, args = "SELECT * FROM actions", ()
        if status:
            q, args = q + " WHERE status=?", (status.value,)
        with closing(self._conn()) as c:
            return [self._row_to_action(r) for r in c.execute(q + " ORDER BY created_at, id", args)]

    def get(self, action_id: str) -> ProposedAction:
        with closing(self._conn()) as c:
            r = c.execute("SELECT * FROM actions WHERE id=?", (action_id,)).fetchone()
        if r is None:
            raise ApprovalError(f"unknown action {action_id}")
        return self._row_to_action(r)

    def approve(self, crm: CRM, action_id: str, edited_payload: dict[str, Any] | None = None) -> ProposedAction:
        action = self.get(action_id)
        if action.status is not ActionStatus.PENDING:
            raise ApprovalError(f"{action_id} is already {action.status.value}")
        # Re-validate (possibly human-edited) payload before touching the CRM.
        final = validate_action(
            crm, action.type, action.deal_id, edited_payload or action.payload, action.reason, action.evidence
        )
        with closing(self._conn()) as c, c:
            claimed = c.execute(
                "UPDATE actions SET status='approved', payload=?, decided_at=? WHERE id=? AND status='pending'",
                (json.dumps(final), utcnow().isoformat(), action_id),
            ).rowcount
            if claimed != 1:
                raise ApprovalError(f"{action_id} was decided by someone else")
            self._audit(c, action_id, "approved", {"edited": edited_payload is not None})
        try:
            crm.apply(action.type, action.deal_id, final)
        except Exception as e:
            with closing(self._conn()) as c, c:
                c.execute("UPDATE actions SET status='failed' WHERE id=?", (action_id,))
                self._audit(c, action_id, "apply_failed", str(e))
            raise
        return self.get(action_id)

    def reject(self, action_id: str) -> ProposedAction:
        with closing(self._conn()) as c, c:
            n = c.execute(
                "UPDATE actions SET status='rejected', decided_at=? WHERE id=? AND status='pending'",
                (utcnow().isoformat(), action_id),
            ).rowcount
            if n != 1:
                raise ApprovalError(f"{action_id} not found or not pending")
            self._audit(c, action_id, "rejected")
        return self.get(action_id)

    def audit_log(self, action_id: str | None = None) -> list[dict[str, Any]]:
        q, args = "SELECT * FROM audit", ()
        if action_id:
            q, args = q + " WHERE action_id=?", (action_id,)
        with closing(self._conn()) as c:
            return [dict(r) for r in c.execute(q + " ORDER BY ts", args)]


__all__ = ["ApprovalStore", "ApprovalError", "PolicyViolation"]
