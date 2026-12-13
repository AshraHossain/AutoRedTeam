# AutoRedTeam — Tasks

SuperClaude Framework task tracker. Source of truth for module status is
`PLANNING.md`'s "Status" checklist; this file breaks the next work down into
actionable items and holds the backlog.

## In progress / next up

- [ ] Migrate CI (`.github/workflows/`) from `pip install -r requirements.txt`
      to `uv sync --extra dev` / `uv run pytest` now that `pyproject.toml` +
      `uv.lock` are the authoritative dependency source
- [ ] Live 4-service portfolio validation run (SentinelAI/NexusAI/EvalOps all
      reachable) — the Docker smoke test already covers the flow with a mock
      target + mock LLM, so this is optional hardening, not a blocker
- [ ] Decide whether `requirements.txt` should be deleted now that
      `pyproject.toml`/`uv.lock` are authoritative, or kept deprecated for
      any tooling (e.g. the current CI step) that still reads it directly —
      see reasoning in the framework-migration commit

## Backlog

- [x] `.graphify_python` removed and added to `.gitignore`
- [x] `ApprovalRequest` auto-TTL (`expire_stale_approvals()` enforcing `APPROVAL_TIMEOUT_MINUTES`)
- [x] Durable SQLite HITL checkpointing (`app/orchestrator/checkpointer.py` `SqliteCheckpointSaver`, resolving the `langgraph-checkpoint-sqlite==1.0.4` serializer mismatch)
- [ ] Scheduled/cron campaigns
- [ ] Distributed/multi-worker campaign execution (checkpoint file is
      currently local-disk, single-process)
- [ ] New attack vector examples beyond the current 4 (prompt injection,
      jailbreak, RAG poisoning, autonomous generation) to keep proving the
      "vector is a plugin" claim in practice

## Housekeeping

The following 12 files were uncommitted at the start of this framework
migration. All were reviewed for intent before being touched — none were
blind-discarded or blind-added:

- `app/orchestrator/graph.py`, `app/api/routes/approvals.py`,
  `app/api/routes/campaigns.py`, `app/config.py`, `requirements.txt`,
  `tests/conftest.py`, `tests/test_hitl.py`, `tests/test_orchestrator.py`,
  `tests/test_trace_instrumentation.py`, `tests/test_tracing_extra.py`,
  `.gitignore` (partial — the `*.db-wal`/`*.db-shm` lines) — **committed** as
  a single feature: durable SQLite-backed HITL checkpointing
  (`AsyncSqliteSaver` replacing the in-process `MemorySaver`), closing the
  restart-survivability gap this repo's own `CLAUDE.md`/`README.md` "Known
  Limitations" sections had documented as open. Verified with a new test
  (`test_campaign_survives_restart_at_hitl_gate`) that resumes a paused
  campaign from a second, independent checkpointer connection.
- `.graphify_python` — **committed** as-is (updates the tracked local
  interpreter path to the current `.venv`); flagged above in Backlog as a
  candidate for `.gitignore` since it's machine-specific, but not
  unilaterally untracked during this migration.
- Two stray local files, `autoredteam_spike_test.db` and
  `autoredteam_spike_test.db-journal`, were **not** part of the 12 tracked
  changes — `*.db`/`*.db-journal` were already in `.gitignore` before this
  migration, so they were never tracked and needed no action.

- [x] Adopt SuperClaude Framework structure (this phase)
- [x] Migrate to UV-based dependency management (this phase)
