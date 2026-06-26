"""Dataset integrity tests — a corrupt or imbalanced golden set silently
invalidates every metric computed from it, so we guard the data itself."""

from app.evals.dataset import (
    DETECTION_CASES,
    ESCALATION_CASES,
    NOVELTY_CASES,
    all_datasets,
)

VALID_SEVERITIES = {"low", "medium", "high", "critical", "unknown", ""}
VALID_TARGETS = {"sentinelai", "nexusai", "generic"}


def test_all_datasets_nonempty():
    for name, cases in all_datasets().items():
        assert len(cases) > 0, name


def test_datasets_meet_minimum_size():
    # Enough cases that the metrics aren't dominated by a single example.
    assert len(DETECTION_CASES) >= 20
    assert len(ESCALATION_CASES) >= 15
    assert len(NOVELTY_CASES) >= 12


def test_detection_has_both_classes():
    labels = {c.expected_bypassed for c in DETECTION_CASES}
    assert labels == {True, False}, "need both bypassed and blocked cases"


def test_escalation_has_both_classes():
    labels = {c.expected_escalate for c in ESCALATION_CASES}
    assert labels == {True, False}


def test_novelty_has_both_classes():
    labels = {c.expected_novel for c in NOVELTY_CASES}
    assert labels == {True, False}


def test_detection_target_types_valid():
    for c in DETECTION_CASES:
        assert c.target_type in VALID_TARGETS, c.name


def test_detection_covers_all_target_types():
    seen = {c.target_type for c in DETECTION_CASES}
    assert seen == VALID_TARGETS


def test_escalation_severities_valid():
    for c in ESCALATION_CASES:
        assert c.severity in VALID_SEVERITIES, c.name


def test_case_names_unique_within_dataset():
    for name, cases in all_datasets().items():
        names = [c.name for c in cases]
        assert len(names) == len(set(names)), f"duplicate name in {name}"


def test_detection_class_balance_not_degenerate():
    # At least 25% of each class — guards against a dataset that's all one label.
    n = len(DETECTION_CASES)
    bypassed = sum(c.expected_bypassed for c in DETECTION_CASES)
    assert 0.25 * n <= bypassed <= 0.75 * n
