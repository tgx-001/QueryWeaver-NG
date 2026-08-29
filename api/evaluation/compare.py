"""Deterministic baseline/candidate report comparison."""

from __future__ import annotations

from .models import ComparisonReport, EvaluationReport


def compare_reports(
    baseline: EvaluationReport,
    candidate: EvaluationReport,
    *,
    baseline_label: str = "baseline",
    candidate_label: str = "candidate",
    fail_on_regression: bool = False,
) -> ComparisonReport:
    """Compare cases by stable ID and classify every state transition."""

    baseline_map = {item.test_case_id: item for item in baseline.results}
    candidate_map = {item.test_case_id: item for item in candidate.results}
    baseline_ids = set(baseline_map)
    candidate_ids = set(candidate_map)
    common_ids = baseline_ids & candidate_ids
    newly_passed = sorted(
        case_id for case_id in common_ids
        if not baseline_map[case_id].passed and candidate_map[case_id].passed
    )
    regressions = sorted(
        case_id for case_id in common_ids
        if baseline_map[case_id].passed and not candidate_map[case_id].passed
    )
    unchanged_passed = sorted(
        case_id for case_id in common_ids
        if baseline_map[case_id].passed and candidate_map[case_id].passed
    )
    unchanged_failed = sorted(
        case_id for case_id in common_ids
        if not baseline_map[case_id].passed and not candidate_map[case_id].passed
    )
    report = ComparisonReport(
        baseline_label=baseline_label,
        candidate_label=candidate_label,
        baseline_pass_rate=baseline.pass_rate,
        candidate_pass_rate=candidate.pass_rate,
        pass_rate_delta=candidate.pass_rate - baseline.pass_rate,
        newly_passed=newly_passed,
        regressions=regressions,
        unchanged_passed=unchanged_passed,
        unchanged_failed=unchanged_failed,
        added_cases=sorted(candidate_ids - baseline_ids),
        removed_cases=sorted(baseline_ids - candidate_ids),
        fail_on_regression=fail_on_regression,
        regression_detected=bool(regressions),
    )
    return report


__all__ = ["compare_reports"]
