import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.approvals import ApprovalStore  # noqa: E402
from app.crm.fake import FakeCRM  # noqa: E402
from app.seed import write_seed  # noqa: E402
from app.tools import ToolContext  # noqa: E402
from app.tracing import Tracer  # noqa: E402

AS_OF = date(2026, 12, 9)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in ("GEMINI_API_KEY", "LANGFUSE_SECRET_KEY", "SF_CONSUMER_KEY", "SF_CONSUMER_SECRET"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def crm(tmp_path):
    write_seed(tmp_path, AS_OF)
    return FakeCRM(tmp_path / "crm.json")


@pytest.fixture
def store(tmp_path):
    return ApprovalStore(tmp_path / "approvals.db")


@pytest.fixture
def tracer(tmp_path):
    return Tracer(tmp_path / "traces", run_id="test-run")


@pytest.fixture
def ctx(crm, store):
    return ToolContext(crm, store, run_id="test-run", max_actions=10)
