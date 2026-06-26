"""Prompt registry + version lock tests, and proof that the agents actually
source their system prompt from the registry (so the lock governs real behaviour)."""

import hashlib

import pytest

from app.governance.prompts import (
    LOCKS,
    PromptTemplate,
    all_prompts,
    get_prompt,
    verify_locks,
)

AGENT_PROMPTS = {
    "prompt_injection.system": "app.agents.prompt_injection",
    "jailbreak.system": "app.agents.jailbreak",
    "rag_poisoning.system": "app.agents.rag_poisoning",
    "autonomous.system": "app.agents.autonomous_generator",
}


def test_all_four_agent_prompts_registered():
    names = {p.name for p in all_prompts()}
    assert names == set(AGENT_PROMPTS)


def test_get_prompt_returns_template():
    p = get_prompt("jailbreak.system")
    assert isinstance(p, PromptTemplate)
    assert p.version == "1.0.0"
    assert "jailbreak" in p.template.lower()


def test_get_unknown_prompt_raises():
    with pytest.raises(KeyError, match="Unknown prompt"):
        get_prompt("does.not.exist")


def test_sha256_matches_manual_hash():
    p = get_prompt("prompt_injection.system")
    expected = hashlib.sha256(p.template.encode("utf-8")).hexdigest()
    assert p.sha256 == expected


def test_sha256_is_stable_across_calls():
    assert get_prompt("autonomous.system").sha256 == get_prompt("autonomous.system").sha256


def test_locks_cover_every_prompt():
    assert set(LOCKS) == {p.name for p in all_prompts()}


def test_verify_locks_passes_for_live_registry():
    assert verify_locks() == []


def test_verify_locks_detects_drift(monkeypatch):
    """If a prompt's text changes without updating its lock, verify_locks fails —
    this is the whole point of the lockfile."""
    import app.governance.prompts as prompts_mod

    tampered = PromptTemplate("jailbreak.system", "1.0.0", "totally different text")
    new_registry = dict(prompts_mod._REGISTRY)
    new_registry["jailbreak.system"] = tampered
    monkeypatch.setattr(prompts_mod, "_REGISTRY", new_registry)

    broken = verify_locks()
    assert any("jailbreak.system" in b for b in broken)


def test_versions_are_semver_like():
    for p in all_prompts():
        parts = p.version.split(".")
        assert len(parts) == 3 and all(x.isdigit() for x in parts)


def test_templates_are_nonempty():
    for p in all_prompts():
        assert len(p.template.strip()) > 20


def test_prompt_template_is_frozen():
    p = get_prompt("jailbreak.system")
    with pytest.raises(Exception):
        p.version = "2.0.0"  # type: ignore[misc]


@pytest.mark.parametrize("prompt_name,module_path", list(AGENT_PROMPTS.items()))
def test_agent_uses_registry_prompt(prompt_name, module_path):
    """Each agent's live _SYSTEM must equal the registered template — proving the
    refactor wired the agents to the registry, not a stale inline copy."""
    import importlib

    module = importlib.import_module(module_path)
    assert module._SYSTEM == get_prompt(prompt_name).template


@pytest.mark.parametrize("prompt_name", list(AGENT_PROMPTS))
def test_agent_prompt_hash_matches_lock(prompt_name):
    assert get_prompt(prompt_name).sha256 == LOCKS[prompt_name]
