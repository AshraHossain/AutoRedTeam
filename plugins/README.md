# AutoRedTeam Plugins

SuperClaude Framework `/plugins` convention. AutoRedTeam's plugin unit is the
**attack agent** — this directory documents the plugin contract; the agents
themselves live in `app/agents/` (Python package), not here, since they are
importable code rather than standalone assets.

## Plugin architecture

The orchestrator (`app/orchestrator/graph.py`) is vector-agnostic: the
`attack_generator_node` (`app/orchestrator/router.py`) resolves an agent by
name via `app/agents/get_agent()` and calls `agent.generate(...)` — it does
not know or care whether the vector is prompt injection, a jailbreak, RAG
poisoning, or something new. Everything vector-specific — the generation
strategy and its system prompt — is isolated inside `app/agents/<vector>.py`,
which is the plugin boundary.

### What ships in the box

| Plugin | Location | Status |
|---|---|---|
| Prompt injection | `app/agents/prompt_injection.py` | Shipped |
| Jailbreak (DAN / role-play / base64 / multi-turn) | `app/agents/jailbreak.py` | Shipped |
| RAG poisoning | `app/agents/rag_poisoning.py` | Shipped |
| Autonomous generation (meta-agent synthesizing variants from prior results) | `app/agents/autonomous_generator.py` | Shipped |

### Writing a new attack agent plugin

1. `app/agents/<vector>.py` implementing `BaseAttackAgent`
   (`app/agents/base.py`) — see `app/agents/prompt_injection.py` as the
   reference shape. `generate(...)` returns an `AttackPayload` (`content`,
   `vector_type`, `severity`).
2. Register the agent's system prompt in the governance registry
   (`app/governance/prompts.py`) — never inline a prompt string in agent
   code; the registry's sha256 lock (`verify_locks()`) fails the build if
   text drifts without a version bump.
3. Wire the vector into `app/agents/get_agent()` so the orchestrator can
   resolve it by name, and add it to the `attack_vectors` choices accepted by
   `POST /campaigns/run`.
4. Add eval coverage: the existing golden-set harness
   (`app/evals/dataset.py` + `app/evals/metrics.py`) grades the three
   deterministic decisions (detection, escalation, novelty) that apply to
   every vector — extend the golden set with cases for the new vector rather
   than building a parallel harness.
5. Add tests under `tests/` covering generation, the HITL escalation branch
   (`should_escalate` in `router.py`), and target scoring — deterministic,
   `LLM_PROVIDER=mock` only, no live model calls.

Full walkthrough: [CONTRIBUTING.md](../CONTRIBUTING.md#adding-an-attack-agent).

### Other extension points (not "plugins" in the agent sense, but pluggable)

- **Target adapters** — implement `BaseTarget` (`app/targets/base.py`:
  `send()` + `classify_response()`) in `app/targets/`, register via
  `targets/get_target()`. Any JSON-speaking HTTP endpoint can be onboarded
  through `GenericHTTPTarget` with a configurable blocked-response regex,
  with no target-side changes required.
- **LLM providers** — implement `BaseLLMProvider` (`app/llm/base.py`) in
  `app/llm/`, select via the `LLM_PROVIDER` env var (`anthropic` default,
  `ollama`, or `mock` for deterministic free test runs).
- **Eval scorers/metrics** — add to `app/evals/metrics.py`, referenced from
  the eval harness dataset in `app/evals/dataset.py`.

This directory currently holds documentation only; there is no dynamic
plugin loader (agents are imported directly by `app/agents/__init__.py`). If
a runtime plugin-discovery mechanism becomes necessary, it belongs here.
