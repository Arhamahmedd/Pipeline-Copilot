"""Command line for the whole loop (the Next.js UI will call the same functions).

  python -m app.cli seed            create synthetic CRM data
  python -m app.cli health          rule-based at-risk table (no API key needed)
  python -m app.cli scan            run the agent (needs GEMINI_API_KEY)
  python -m app.cli pending         show proposals waiting for you
  python -m app.cli approve A-xxxx  approve (applies the change)
  python -m app.cli reject  A-xxxx
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date

from .agent import run_agent
from .approvals import ApprovalError, ApprovalStore
from .config import Settings
from .crm.fake import FakeCRM
from .health import assess
from google.genai import errors as genai_errors

from .llm import GeminiLLM
from .models import ActionStatus
from .policy import PolicyViolation
from .seed import write_seed
from .tools import ToolContext
from .tracing import Tracer


def _load(settings: Settings) -> tuple[FakeCRM, ApprovalStore, dict]:
    crm_path = settings.data_dir / "crm.json"
    if not crm_path.exists():
        sys.exit("No data yet. Run: python -m app.cli seed")
    prefs_path = settings.data_dir / "preferences.json"
    prefs = json.loads(prefs_path.read_text()) if prefs_path.exists() else {}
    return FakeCRM(crm_path), ApprovalStore(settings.db_path), prefs


def cmd_seed(settings: Settings, args: argparse.Namespace) -> None:
    as_of = date.fromisoformat(args.as_of) if args.as_of else date.today()
    write_seed(settings.data_dir, as_of)
    if settings.db_path.exists():
        settings.db_path.unlink()  # a new CRM means old proposals are meaningless
    print(f"Seeded 50 deals as of {as_of} in {settings.data_dir}")


def cmd_health(settings: Settings, args: argparse.Namespace) -> None:
    crm, _, prefs = _load(settings)
    rows = []
    for d in crm.open_deals(args.owner):
        h = assess(d, crm.as_of, prefs.get("stale_days", 14))
        if h.at_risk:
            rows.append((d, h))
    rows.sort(key=lambda r: (-len(r[1].flags), -r[0].amount))
    print(f"{'ID':<7}{'Owner':<14}{'Amount':>8}  {'Idle':>4}  {'ToClose':>7}  Flags")
    for d, h in rows:
        print(f"{d.id:<7}{d.owner:<14}{d.amount:>8}  {h.days_since_activity:>4}  {h.days_to_close:>7}  {', '.join(h.flags)}")
    print(f"\n{len(rows)} at-risk deals as of {crm.as_of}")


def cmd_scan(settings: Settings, args: argparse.Namespace) -> None:
    if not settings.gemini_api_key:
        sys.exit("GEMINI_API_KEY is not set. Put it in backend/.env")
    crm, store, prefs = _load(settings)
    tracer = Tracer(settings.trace_dir, echo=lambda m: print(m, file=sys.stderr, flush=True))
    ctx = ToolContext(crm, store, tracer.run_id, prefs.get("stale_days", 14), prefs.get("max_actions_per_run", 10))
    task = f"Review {args.owner}'s open deals." if args.owner else "Review my team's open deals."
    print(f"Asking {settings.gemini_model} (progress prints below)...", file=sys.stderr, flush=True)
    llm = GeminiLLM(settings.gemini_api_key, settings.gemini_model, fallback_model=settings.gemini_fallback_model,
                    thinking_level=settings.gemini_thinking,
                    on_retry=lambda m: print(f"waiting: {m}", file=sys.stderr, flush=True))
    try:
        result = run_agent(llm, ctx, tracer, prefs, task)
    except genai_errors.APIError as e:
        hint = {
            503: "Google's model is overloaded. Wait a few minutes, or set GEMINI_FALLBACK_MODEL in .env.",
            429: "Rate limit or daily quota reached. Wait, or switch GEMINI_MODEL.",
            404: "Model name not found. Check GEMINI_MODEL against the list in AI Studio.",
            400: "Request rejected. Send the full message to your developer.",
            403: "Key rejected. Check GEMINI_API_KEY in backend/.env.",
        }.get(e.code, "Unexpected API error.")
        sys.exit(f"Gemini error {e.code}: {hint}\nTrace so far: {tracer.path}")
    print(result.final_text)
    print(f"\nProposals created: {len(result.action_ids)} | {result.summary}")
    print(f"Trace: {tracer.path}")


def cmd_pending(settings: Settings, args: argparse.Namespace) -> None:
    _, store, _ = _load(settings)
    actions = store.list(ActionStatus.PENDING)
    for a in actions:
        print(f"\n[{a.id}] {a.type.value} on {a.deal_id}\n  change : {json.dumps(a.payload)}\n  reason : {a.reason}")
        for e in a.evidence:
            print(f"  evidence: {e}")
    print(f"\n{len(actions)} pending")


def cmd_decide(settings: Settings, args: argparse.Namespace) -> None:
    crm, store, _ = _load(settings)
    try:
        a = store.approve(crm, args.id) if args.cmd == "approve" else store.reject(args.id)
    except (ApprovalError, PolicyViolation) as e:
        sys.exit(f"Refused: {e}")
    print(f"{a.id} -> {a.status.value}")


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="pipeline-copilot")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("seed"); s.add_argument("--as-of")
    for name in ("health", "scan"):
        x = sub.add_parser(name); x.add_argument("--owner")
    sub.add_parser("pending")
    for name in ("approve", "reject"):
        x = sub.add_parser(name); x.add_argument("id")
    args = p.parse_args(argv)
    handler = {"seed": cmd_seed, "health": cmd_health, "scan": cmd_scan, "pending": cmd_pending,
               "approve": cmd_decide, "reject": cmd_decide}[args.cmd]
    handler(Settings.load(), args)


if __name__ == "__main__":
    main()
