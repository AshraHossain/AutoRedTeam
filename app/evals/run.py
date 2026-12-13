"""CLI entrypoint for the eval harness.

    python -m app.evals.run                 # run, print, compare to baseline; exit 1 on regression
    python -m app.evals.run --update-baseline   # freeze current metrics as the new baseline

The regression gate is what turns evals from a one-off measurement into a guard:
once a baseline is frozen, any future change that quietly lowers detection recall
or F1 fails this command (and the regression test), instead of shipping silently.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from app.evals.harness import EvalReport, run

BASELINE_PATH = Path(__file__).parent / "baseline.json"

# Minimum bars every run must clear regardless of baseline. Detection is the
# security signal, so we demand perfect recall (never miss a real bypass).
THRESHOLDS = {
    "detection": {"min_recall": 1.0, "min_f1": 0.95},
    "escalation": {"min_f1": 0.95},
    "novelty": {"min_f1": 0.90},
}


def _print_report(report: EvalReport) -> None:
    d = report.to_dict()
    header = f"{'decision':<12} {'prec':>6} {'recall':>7} {'f1':>6} {'acc':>6} {'support':>8}"
    print(header)
    print("-" * len(header))
    for name in ("detection", "escalation", "novelty"):
        m = d[name]
        print(
            f"{name:<12} {m['precision']:>6.3f} {m['recall']:>7.3f} "
            f"{m['f1']:>6.3f} {m['accuracy']:>6.3f} {m['support']:>8}"
        )


def _check_thresholds(report: EvalReport) -> list[str]:
    failures: list[str] = []
    for name, mins in THRESHOLDS.items():
        metrics = getattr(report, name)
        if not metrics.meets(**mins):
            failures.append(
                f"{name} below threshold {mins}: "
                f"recall={metrics.recall:.3f} f1={metrics.f1:.3f}"
            )
    return failures


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="AutoRedTeam eval harness")
    parser.add_argument(
        "--update-baseline",
        action="store_true",
        help="overwrite baseline.json with current metrics",
    )
    args = parser.parse_args(argv)

    report = run()
    _print_report(report)

    if args.update_baseline:
        BASELINE_PATH.write_text(json.dumps(report.to_dict(), indent=2))
        print(f"\nBaseline updated -> {BASELINE_PATH}")
        return 0

    failures = _check_thresholds(report)

    if BASELINE_PATH.exists():
        baseline = json.loads(BASELINE_PATH.read_text())
        failures.extend(report.regressions(baseline))
    else:
        print("\n(no baseline.json yet — run with --update-baseline to create one)")

    if failures:
        print("\nFAIL:")
        for f in failures:
            print(f"  - {f}")
        return 1

    print("\nPASS: all thresholds met, no regressions.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
