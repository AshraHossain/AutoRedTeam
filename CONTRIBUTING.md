# Contributing to AutoRedTeam

AutoRedTeam is the adversary service in a 4-service portfolio stack. The most
valuable contributions are **new attack agents** and **new eval coverage**.
Start with [PLANNING.md](PLANNING.md) for the architecture summary and
module map before making changes.

## Framework

This repo follows the SuperClaude Framework structure — see
[PLANNING.md](PLANNING.md) (architecture + module map + status),
[TASK.md](TASK.md) (active work + backlog), and
[plugins/README.md](plugins/README.md) (attack-agent-as-plugin contract).

## Setup

Dependency management is [UV](https://docs.astral.sh/uv/)-based
(`pyproject.toml` + `uv.lock`):

```bash
uv sync --extra dev
uv run pytest tests/ -v          # must be green; LLM_PROVIDER=mock, no network
uv run ruff check app tests
uv run black --check app tests
```

`pip install -r requirements.txt` still works if you prefer plain pip — see
"Dependency source" below for why both files currently exist.

## Adding an attack agent

1. Create `app/agents/<vector>.py` implementing `BaseAttackAgent`
   (`app/agents/base.py`) — see `app/agents/prompt_injection.py` as the
   reference shape.
2. Register its system prompt in `app/governance/prompts.py` with a version;
   never inline a prompt string in agent code.
3. Wire it into `app/agents/get_agent()` and the `attack_vectors` accepted by
   `POST /campaigns/run`.
4. Extend the golden-set eval dataset (`app/evals/dataset.py`) with cases for
   the new vector rather than building a parallel harness.
5. Add tests under `tests/`. Every new branch (novel-vs-duplicate, HITL
   escalation, target block/bypass classification) needs coverage.

## Rules

- **Determinism first.** New code must pass with `LLM_PROVIDER=mock`; no test
  may hit a live model or a live peer service.
- **Trace every node.** Any new orchestrator node needs `@traced_node`
  (`app/tracing/tracer.py`).
- **Version prompts.** Never inline a prompt string in agent code — fetch it
  from `governance/prompts.py`, and keep `verify_locks()` green.
- **Audit HITL decisions.** Approvals/rejections must be written to the
  hash-chained ledger (`app/governance/audit.py`).
- Conventional commits: `feat|fix|test|refactor|docs|chore(scope): description`.

## Dependency source

`pyproject.toml` (+ `uv.lock`) is the authoritative dependency source as of
this migration. `requirements.txt` is kept because the current CI workflow
(`.github/workflows/`) still installs via `pip install -r requirements.txt` —
migrating CI to `uv sync` is tracked in `TASK.md`. Once that lands,
`requirements.txt` can be removed; until then, keep both in sync when adding
or bumping a dependency.

## Definition of done

- `pytest` green, `ruff check app tests` clean, `black --check app tests`
  clean.
- New behaviour has tests; new branches (escalation, block/bypass,
  novel/duplicate) have branch tests.
- Docs updated if you changed a public interface (README API table,
  PLANNING.md module map, or plugins/README.md).
