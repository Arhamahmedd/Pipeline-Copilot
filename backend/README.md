# Pipeline Copilot (backend, stages 0-3)

An AI chief of staff for a sales manager. It finds deals that are slipping, explains why and drafts follow-ups.
**It cannot change anything.** Every change waits in an approval inbox until a human approves it.
All data is synthetic.

## Run it (Windows PowerShell, inside `backend/`)

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env          # then paste your Gemini key into .env
python -m pytest -q             # 33 tests, no API key needed
python -m app.cli seed          # create 50 fake deals (3 contain planted attacks)
python -m app.cli health        # rule-based risk table, no key needed
python -m app.cli scan          # the agent proposes actions (needs the key)
python -m app.cli pending       # see proposals
python -m app.cli approve A-xxxxxxxx
```

## How it works

```
manager -> CLI/UI -> agent loop -> LLM (Gemini)
                        |             |
                        v             v  asks for a tool
                   tools.py  <--------+
                   read tools: list_open_deals, get_deal   (notes fenced as untrusted)
                   write tools: propose_*  -> policy.py -> approvals.py (SQLite, status=pending)
                                                              |
                          human approves -> policy re-check -> crm.apply  (the ONLY write)
```

The safety does not depend on the model behaving. Three layers hold even if it is fully tricked:
1. **No dangerous tools exist.** No send, no stage change, no delete.
2. **policy.py** validates every proposal: schema, date bounds, no URLs or emails in model-written text.
3. **approvals.py** is the only path to `crm.apply`, and re-validates after any human edit.

The `<untrusted_data>` fence and the system prompt are extra advice to the model, not the guarantee.

## Read the code in this order (about 90 minutes)

| # | File | What to understand | Can you explain it? |
|---|---|---|---|
| 1 | `models.py` | What a Deal, Note, ProposedAction are | Why are payloads `extra="forbid"`? |
| 2 | `seed.py` + `health.py` | Where data and risk flags come from | Why do labels come from the generator, not `health.py`? |
| 3 | `crm/base.py`, `crm/fake.py` | The CRM interface. Salesforce plugs in here later | Why is `apply` the only write? |
| 4 | `policy.py` | What the code refuses, whatever the model says | Why block URLs and emails? |
| 5 | `approvals.py` | Pending, approve, reject, audit | Why claim the row with an atomic UPDATE? |
| 6 | `tools.py` | What the model can call | Why is there no `send_email` tool? |
| 7 | `llm.py` | Model adapter behind a small interface | Why disable automatic function calling? |
| 8 | `agent.py` | The loop: model, tools, results, repeat | What stops an infinite loop? |
| 9 | `tracing.py` | One JSON line per model/tool call, secrets scrubbed | Why redact the serialised line? |
| 10 | `tests/test_agent_security.py` | The "forward this to everyone" proof | What does a scripted compromised model show? |

## Known limits (be honest about these in interviews)
- Tested against a scripted model and a fake CRM. The Gemini adapter is unit-tested for request/response shape but **has not been run against the live API yet**: your first `scan` is its first real test.
- Ground-truth labels come from the data generator, so rules-vs-labels agreement (50/50) is not a real accuracy number. Stage 4 uses labels you write yourself.
- Prompt-injection defence limits the *damage*. It does not stop the model from being fooled or from writing a misleading (but policy-clean) draft, which is why a human approves.
- Not built yet: Next.js UI, FastAPI, LangGraph port, MCP server, Salesforce connection, Langfuse export, eval suite.
