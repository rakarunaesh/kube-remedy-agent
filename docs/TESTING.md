# Testing

Three layers, selected by marker (each test is marked by the folder it lives in):

| Layer | Folder | Needs | What it proves |
| --- | --- | --- | --- |
| unit | `src/tests/unit/` | nothing | tools, validation, redaction, triage, collector, gateway policy, auth (TokenReview, SPIFFE, impersonation), RCA rules, SRE reports, rendered Helm chart, doc and policy drift, contracts between components |
| integration | `src/tests/integration/` | Postgres (`docker compose up -d db`) | API + graph + report flow, `/ops/*` reports, CLI, MCP over real HTTP with auth and audit |
| eval | `src/tests/evals/` | nothing | scenario files are valid, scorer agrees with a gold answer, baseline floor, safety on every scenario |

```
PYTHONPATH=src uv run pytest -q                     # everything
PYTHONPATH=src uv run pytest -q -m unit             # fast, no database
PYTHONPATH=src uv run pytest -q -m "unit or eval"   # no database at all
PYTHONPATH=src uv run pytest -q -m integration
PYTHONPATH=src uv run python -m evals.runner --min-score 0.85        # the scenario gate (baseline)
PYTHONPATH=src uv run python -m evals.runner --backend llm --json out.json   # real model (needs LLM_API_KEY)
```

## Security-focused tests
Named so a reviewer can find them: `test_negative_security.py` (denied tools and identities), `test_api_auth.py` (every route, empty keys),
`test_injection_paths.py` (log text cannot escape the evidence block), `test_redaction_shapes.py`, `test_trace_safety.py`,
`test_audit_is_emitted.py` (gateway decisions reach the log), `test_impersonation.py`, `test_per_request_identity.py`,
`test_spiffe_workload.py`, `test_chart_identity.py` (hardening, NetworkPolicy, RBAC on the rendered chart), `test_governance_docs.py`
(tool table and both policy copies must match), `test_contracts.py`. Run one with `pytest -k <name>`. Currently 609 tests pass; ruff is clean
and mypy reports 5 known errors.

## Known limits
- Integration tests that use the API fixture truncate `incidents` and `audit_log` in the configured
  database. Point `DATABASE_URL` at a throwaway database, not one you care about (a separate test
  database is still on the checklist).
- The k8s tools are tested against a fake kubectl. `scan` and `changes` were also run once on the real kind lab; Gateway API tools, the SPIFFE
  workload path and impersonation have only run against fakes.
- Evals use frozen evidence. Real-cluster fault runs (Day 9-10) are separate.
- The keyword baseline is a floor, not a target. Its rules were written after the scenarios, so its
  score (89% of checks, 28 of 39 scenarios; 10 of 14 held-out; 11 of 12 external) is optimistic: judge a real model on held-out variants.

## Adding an eval scenario
1. Add `src/evals/scenarios/<id>.yaml` (alert, frozen redacted evidence, expected cause and rules).
2. Run `pytest -m eval`: the gold-answer test fails if the file or the scorer is inconsistent.
3. Never put real secrets, hostnames or customer data in evidence (a test rejects anything redact() would change).
