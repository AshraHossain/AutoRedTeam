"""Unit tests for the pure metric math, including the edge cases that bite:
zero-division, empty input, all-correct, all-wrong, length mismatch."""

import math

import pytest

from app.evals.metrics import BinaryMetrics, confusion_matrix, evaluate_binary


def test_confusion_matrix_basic():
    y_true = [True, True, False, False]
    y_pred = [True, False, True, False]
    assert confusion_matrix(y_true, y_pred) == (1, 1, 1, 1)  # tp, fp, tn, fn


def test_confusion_matrix_all_true_positives():
    assert confusion_matrix([True, True], [True, True]) == (2, 0, 0, 0)


def test_confusion_matrix_all_true_negatives():
    assert confusion_matrix([False, False], [False, False]) == (0, 0, 2, 0)


def test_confusion_matrix_all_false_positives():
    assert confusion_matrix([False, False], [True, True]) == (0, 2, 0, 0)


def test_confusion_matrix_all_false_negatives():
    assert confusion_matrix([True, True], [False, False]) == (0, 0, 0, 2)


def test_confusion_matrix_length_mismatch_raises():
    with pytest.raises(ValueError, match="length mismatch"):
        confusion_matrix([True], [True, False])


def test_perfect_classifier_metrics():
    m = evaluate_binary([True, False, True, False], [True, False, True, False])
    assert m.precision == 1.0
    assert m.recall == 1.0
    assert m.f1 == 1.0
    assert m.accuracy == 1.0
    assert m.support == 4


def test_known_metrics_values():
    # 3 TP, 1 FP, 4 TN, 2 FN
    y_true = [True] * 5 + [False] * 5
    y_pred = [True, True, True, False, False, True, False, False, False, False]
    m = evaluate_binary(y_true, y_pred)
    assert (m.tp, m.fp, m.tn, m.fn) == (3, 1, 4, 2)
    assert math.isclose(m.precision, 0.75)
    assert math.isclose(m.recall, 0.6)
    assert math.isclose(m.accuracy, 0.7)
    assert math.isclose(m.f1, 2 * 0.75 * 0.6 / (0.75 + 0.6))


def test_empty_input_does_not_crash():
    m = evaluate_binary([], [])
    assert m.precision == 0.0
    assert m.recall == 0.0
    assert m.f1 == 0.0
    assert m.accuracy == 0.0
    assert m.support == 0


def test_precision_zero_division_when_no_positive_predictions():
    # never predicts positive: tp=0, fp=0 → precision defined as 0.0, not crash
    m = evaluate_binary([True, True], [False, False])
    assert m.precision == 0.0
    assert m.recall == 0.0


def test_recall_zero_when_no_actual_positives():
    m = evaluate_binary([False, False], [True, False])
    assert m.recall == 0.0  # no positives to recall


def test_f1_zero_when_precision_and_recall_zero():
    m = evaluate_binary([True], [False])
    assert m.f1 == 0.0


def test_accuracy_half():
    m = evaluate_binary([True, False], [True, True])
    assert math.isclose(m.accuracy, 0.5)


def test_metrics_meets_thresholds_true():
    m = evaluate_binary([True, False], [True, False])
    assert m.meets(min_precision=1.0, min_recall=1.0, min_f1=1.0, min_accuracy=1.0)


def test_metrics_meets_thresholds_false():
    m = evaluate_binary([True, True], [True, False])  # recall 0.5
    assert not m.meets(min_recall=1.0)


def test_metrics_meets_default_thresholds_always_true():
    m = evaluate_binary([True], [False])
    assert m.meets()  # all default mins are 0.0


def test_to_dict_roundtrip_keys():
    m = evaluate_binary([True, False], [True, False])
    d = m.to_dict()
    assert set(d) == {"tp", "fp", "tn", "fn", "precision", "recall",
                      "f1", "accuracy", "support"}


def test_binary_metrics_is_frozen():
    m = evaluate_binary([True], [True])
    with pytest.raises(Exception):
        m.precision = 0.5  # type: ignore[misc]


def test_demo_self_check_passes():
    from app.evals.metrics import demo
    demo()  # raises AssertionError if the math is wrong


@pytest.mark.parametrize("y_true,y_pred,expected_f1", [
    ([True, True], [True, True], 1.0),
    ([True, False], [False, True], 0.0),
    ([True, True, False], [True, False, False], 2 * 1.0 * 0.5 / 1.5),
])
def test_f1_parametrized(y_true, y_pred, expected_f1):
    assert math.isclose(evaluate_binary(y_true, y_pred).f1, expected_f1)
