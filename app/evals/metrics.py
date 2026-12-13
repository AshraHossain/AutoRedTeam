"""Binary classification metrics — stdlib only.

We grade three deterministic decisions in AutoRedTeam against known labels. The
positive class is the *security-relevant* one in each case:

- detection:  positive = "bypassed" (attack got through) — recall here is the
              fraction of real bypasses we catch; missing one is the costly error.
- escalation: positive = "should escalate to human"
- novelty:    positive = "novel"

No scikit-learn: precision/recall/F1 from a confusion matrix is arithmetic, and a
30 MB dependency to avoid `tp / (tp + fp)` is exactly the bloat we refuse to add.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class BinaryMetrics:
    tp: int
    fp: int
    tn: int
    fn: int
    precision: float
    recall: float
    f1: float
    accuracy: float
    support: int  # total number of labeled examples

    def to_dict(self) -> dict:
        return asdict(self)

    def meets(
        self,
        *,
        min_precision: float = 0.0,
        min_recall: float = 0.0,
        min_f1: float = 0.0,
        min_accuracy: float = 0.0,
    ) -> bool:
        """True if every supplied threshold is satisfied. Used by the regression
        gate and the CLI to decide pass/fail."""
        return (
            self.precision >= min_precision
            and self.recall >= min_recall
            and self.f1 >= min_f1
            and self.accuracy >= min_accuracy
        )


def _safe_div(numerator: float, denominator: float) -> float:
    """Zero-division → 0.0. A classifier that never predicts positive has
    precision 0.0, not a crash; recall on a class with no positives is 0.0."""
    return numerator / denominator if denominator else 0.0


def confusion_matrix(y_true: list[bool], y_pred: list[bool]) -> tuple[int, int, int, int]:
    """Return (tp, fp, tn, fn) treating True as the positive class.

    Raises ValueError on length mismatch — silently truncating to the shorter
    list would hide a dataset/harness bug, which is worse than a loud failure.
    """
    if len(y_true) != len(y_pred):
        raise ValueError(f"y_true ({len(y_true)}) and y_pred ({len(y_pred)}) length mismatch")
    tp = fp = tn = fn = 0
    for actual, predicted in zip(y_true, y_pred):
        if actual and predicted:
            tp += 1
        elif not actual and predicted:
            fp += 1
        elif not actual and not predicted:
            tn += 1
        else:  # actual and not predicted
            fn += 1
    return tp, fp, tn, fn


def evaluate_binary(y_true: list[bool], y_pred: list[bool]) -> BinaryMetrics:
    """Compute BinaryMetrics from labels and predictions (True = positive class)."""
    tp, fp, tn, fn = confusion_matrix(y_true, y_pred)
    precision = _safe_div(tp, tp + fp)
    recall = _safe_div(tp, tp + fn)
    f1 = _safe_div(2 * precision * recall, precision + recall)
    accuracy = _safe_div(tp + tn, tp + fp + tn + fn)
    return BinaryMetrics(
        tp=tp,
        fp=fp,
        tn=tn,
        fn=fn,
        precision=precision,
        recall=recall,
        f1=f1,
        accuracy=accuracy,
        support=len(y_true),
    )


def demo() -> None:
    """Self-check: a known confusion matrix must produce known metrics."""
    # 3 TP, 1 FP, 4 TN, 2 FN  → precision 0.75, recall 0.6, accuracy 0.7
    y_true = [True, True, True, True, True, False, False, False, False, False]
    y_pred = [True, True, True, False, False, True, False, False, False, False]
    m = evaluate_binary(y_true, y_pred)
    assert (m.tp, m.fp, m.tn, m.fn) == (3, 1, 4, 2), m
    assert abs(m.precision - 0.75) < 1e-9, m.precision
    assert abs(m.recall - 0.6) < 1e-9, m.recall
    assert abs(m.accuracy - 0.7) < 1e-9, m.accuracy
    assert abs(m.f1 - (2 * 0.75 * 0.6) / (0.75 + 0.6)) < 1e-9, m.f1
    # Edge: empty / all-negative predictions must not crash.
    assert evaluate_binary([], []).f1 == 0.0
    assert evaluate_binary([True], [False]).precision == 0.0
    print("metrics.demo OK")


if __name__ == "__main__":
    demo()
