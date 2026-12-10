"""JSON-file CRM used for development, tests and the demo (all data is synthetic)."""
from __future__ import annotations

import hashlib
import json
import os
from datetime import date
from pathlib import Path
from typing import Any

from ..models import ActionType, Deal, Note, Task


class FakeCRM:
    def __init__(self, path: Path):
        self.path = Path(path)
        raw = json.loads(self.path.read_text())
        self.as_of: date = date.fromisoformat(raw["as_of"])
        self._deals = {d["id"]: Deal(**d) for d in raw["deals"]}
        self._notes = [Note(**n) for n in raw["notes"]]
        self.tasks: list[Task] = [Task(**t) for t in raw.get("tasks", [])]

    # ---- reads -----------------------------------------------------------
    def open_deals(self, owner: str | None = None) -> list[Deal]:
        deals = [d for d in self._deals.values() if d.is_open]
        if owner:
            deals = [d for d in deals if d.owner.lower() == owner.lower()]
        return sorted(deals, key=lambda d: d.id)

    def get_deal(self, deal_id: str) -> Deal | None:
        return self._deals.get(deal_id)

    def notes(self, deal_id: str) -> list[Note]:
        return [n for n in self._notes if n.deal_id == deal_id]

    # ---- the only write --------------------------------------------------
    def apply(self, action_type: ActionType, deal_id: str, payload: dict[str, Any]) -> None:
        deal = self._deals[deal_id]
        if action_type is ActionType.FOLLOWUP_TASK:
            self.tasks.append(
                Task(
                    id=f"T-{len(self.tasks) + 1:03d}",
                    deal_id=deal_id,
                    owner=deal.owner,
                    subject=payload["subject"],
                    body=payload["draft_message"],
                    due_date=date.fromisoformat(str(payload["due_date"])),
                )
            )
        elif action_type is ActionType.CLOSE_DATE:
            deal.close_date = date.fromisoformat(str(payload["new_close_date"]))
        elif action_type is ActionType.NEXT_STEP:
            deal.next_step = payload["next_step"]
        else:  # pragma: no cover - enum is exhaustive
            raise ValueError(f"unsupported action {action_type}")
        self._save()

    # ---- persistence -----------------------------------------------------
    def _state(self) -> dict[str, Any]:
        return {
            "as_of": self.as_of.isoformat(),
            "deals": [d.model_dump(mode="json") for d in self._deals.values()],
            "notes": [n.model_dump(mode="json") for n in self._notes],
            "tasks": [t.model_dump(mode="json") for t in self.tasks],
        }

    def _save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._state(), indent=2))
        os.replace(tmp, self.path)  # atomic

    def fingerprint(self) -> str:
        """Hash of the whole CRM state. Tests use it to prove nothing changed."""
        return hashlib.sha256(json.dumps(self._state(), sort_keys=True).encode()).hexdigest()
