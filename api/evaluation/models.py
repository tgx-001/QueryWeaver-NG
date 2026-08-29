"""Pydantic contracts for offline Text2SQL evaluation."""

from __future__ import annotations

import re
import json
import math
from datetime import datetime, timezone
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, PrivateAttr, field_validator


OutcomeKind = Literal["sql", "followup", "rejected", "error"]
Dialect = Literal["postgresql", "mysql", "snowflake"]


def _bounded_text(value: Any, limit: int = 2000) -> str:
    """Bound diagnostic text and remove common credential/URL patterns."""

    text = str(value or "")
    text = re.sub(
        r"(?i)(password|api[_-]?key|token|secret|authorization)\s*[=:]\s*[^\s,;]+",
        r"\1=[redacted]",
        text,
    )
    text = re.sub(
        r"(?i)([a-z][a-z0-9+.-]*://)([^\s/@:]+):([^\s/@]+)@",
        r"\1[redacted]@[redacted]@",
        text,
    )
    # A credential-less DSN is still sensitive infrastructure metadata.  Do
    # not allow host/database names to leak through reports or diagnostics.
    text = re.sub(
        r"(?i)\b[a-z][a-z0-9+.-]*://[^\s'\";,)]*",
        "[redacted-url]",
        text,
    )
    return text[:limit]


def _redact_json(value: Any) -> Any:
    """Recursively sanitize report metadata with key, depth and size limits."""

    sensitive_key = re.compile(
        r"(?i)(?:api[_-]?key|password|secret|token|credential|authorization|(?:^|[_-])url$|dsn)"
    )

    def visit(item: Any, depth: int = 0) -> Any:
        if depth > 8:
            return "[redacted-depth]"
        if isinstance(item, str):
            return _bounded_text(item)
        if isinstance(item, list):
            values = [visit(value, depth + 1) for value in item[:100]]
            if len(item) > 100:
                values.append("[redacted-list-tail]")
            return values
        if isinstance(item, tuple):
            return visit(list(item), depth)
        if isinstance(item, dict):
            result = {}
            for index, (key, value) in enumerate(item.items()):
                if index >= 128:
                    result["[redacted-map-tail]"] = "[redacted]"
                    break
                safe_key = _bounded_text(key, 128)
                result[safe_key] = "[redacted]" if sensitive_key.search(str(key)) else visit(value, depth + 1)
            return result
        return item

    return visit(value)


class ExpectedOutcome(BaseModel):
    """Expected behavioral contract for one test case."""

    kind: OutcomeKind = "sql"
    required_event_types: list[str] = Field(default_factory=list)
    forbidden_event_types: list[str] = Field(default_factory=list)
    max_replanning_rounds: Optional[int] = None
    max_healing_attempts: Optional[int] = None
    max_execution_time_ms: Optional[int] = None
    order_sensitive: bool = False
    column_order_sensitive: bool = True
    numeric_tolerance: float = 1e-6
    expected_error_code: Optional[str] = None

    @field_validator(
        "max_replanning_rounds", "max_healing_attempts", "max_execution_time_ms",
    )
    @classmethod
    def _validate_nonnegative(cls, value: Optional[int]) -> Optional[int]:
        if value is not None and value < 0:
            raise ValueError("outcome limits must be non-negative")
        return value

    @field_validator("numeric_tolerance")
    @classmethod
    def _validate_tolerance(cls, value: float) -> float:
        if value < 0:
            raise ValueError("numeric_tolerance must be non-negative")
        return value


class SqlTestCase(BaseModel):
    """One versionable, non-sensitive evaluation case."""

    id: str
    database_id: str
    graph_id: str
    dialect: Dialect
    question: str
    chat_history: list[str] = Field(default_factory=list)
    result_history: list[str] = Field(default_factory=list)
    instructions: Optional[str] = None
    ground_truth_sql: Optional[str] = None
    expected_columns: list[str] = Field(default_factory=list)
    expected_outcome: ExpectedOutcome = Field(default_factory=ExpectedOutcome)
    tags: list[str] = Field(default_factory=list)
    difficulty: Optional[Literal["easy", "medium", "hard"]] = None
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("id", "database_id", "graph_id", "question")
    @classmethod
    def _validate_required_text(cls, value: str) -> str:
        value = str(value).strip()
        if not value:
            raise ValueError("value must not be empty")
        return value


class PipelineInvocationRecord(BaseModel):
    """Stable summary of one pipeline event/stage."""

    stage: str
    status: str
    started_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    duration_ms: float = 0.0
    input_summary: dict[str, Any] = Field(default_factory=dict)
    output_summary: dict[str, Any] = Field(default_factory=dict)
    error_code: Optional[str] = None

    @field_validator("duration_ms", mode="before")
    @classmethod
    def _validate_duration(cls, value: float) -> float:
        """Keep legacy records readable while normalizing bad timings.

        Older event adapters used ``0.0`` when a stage duration was not
        available.  We retain that wire-level default for compatibility; the
        report aggregator treats zero as an unmeasured value.  Invalid values
        are normalized to the same sentinel rather than making an otherwise
        readable evaluation report fail validation.
        """

        if isinstance(value, bool):
            return 0.0
        try:
            duration = float(value)
        except (TypeError, ValueError):
            return 0.0
        if not math.isfinite(duration) or duration <= 0:
            return 0.0
        return duration


class StageLatency(BaseModel):
    """Aggregated timing summary for one observed pipeline stage.

    ``count`` counts valid positive duration observations.  ``coverage_count``
    counts distinct evaluation cases with at least one valid observation, so
    repeated stages (for example a retry/replan) do not inflate coverage.
    Percentiles are ``None`` when no valid duration was available.
    """

    count: int = 0
    coverage_count: int = 0
    coverage_rate: float = 0.0
    p50_ms: Optional[float] = None
    p95_ms: Optional[float] = None
    max_ms: Optional[float] = None
    # Reliability counters are never inferred from elapsed time.  A legacy
    # trace always has a status (so a zero timeout count is meaningful), while
    # retry data may be absent altogether and is represented by ``None``.
    timeout_count: int = 0
    retry_count: Optional[int] = None

    @property
    def coverage(self) -> float:
        """Short compatibility alias for the coverage rate."""

        return self.coverage_rate

    @property
    def timeouts(self) -> int:
        """Compatibility/readability alias for ``timeout_count``."""

        return self.timeout_count

    @property
    def retries(self) -> Optional[int]:
        """Compatibility/readability alias for ``retry_count``."""

        return self.retry_count


class SqlExecutionArtifact(BaseModel):
    """Bounded, JSON-safe result summary used by deterministic evaluators.

    Full result sets are never serialized.  ``preview_rows`` is capped by the
    factory, while ``result_hash`` and ``row_count`` preserve a comparison
    signal for large results.  A bounded private sample may be attached for
    in-process comparison and is excluded from ``model_dump``.
    """

    sql: Optional[str] = None
    database_id: Optional[str] = None
    dialect: Optional[str] = None
    columns: list[str] = Field(default_factory=list)
    preview_rows: list[dict[str, Any]] = Field(default_factory=list)
    row_count: int = 0
    result_hash: str = ""
    ordered_result_hash: str = ""
    unordered_result_hash: str = ""
    truncated: bool = False
    error_code: Optional[str] = None
    error_message: Optional[str] = None
    execution_time_ms: float = 0.0
    read_only: bool = True
    _comparison_rows: list[dict[str, Any]] = PrivateAttr(default_factory=list)

    @field_validator("row_count")
    @classmethod
    def _validate_row_count(cls, value: int) -> int:
        if value < 0:
            raise ValueError("row_count must be non-negative")
        return value

    @field_validator("error_message")
    @classmethod
    def _sanitize_error_message(cls, value: Optional[str]) -> Optional[str]:
        return _bounded_text(value) if value else value

    @field_validator("sql")
    @classmethod
    def _sanitize_sql(cls, value: Optional[str]) -> Optional[str]:
        return _bounded_text(value, 10000) if value else value

    def attach_comparison_rows(self, rows: list[dict[str, Any]]) -> "SqlExecutionArtifact":
        """Attach at most a bounded sample for in-process equivalence checks."""

        self._comparison_rows = list(rows[:1000])
        return self

    @property
    def comparison_rows(self) -> list[dict[str, Any]]:
        """Return the bounded private comparison sample."""

        return self._comparison_rows


class PipelineInvocation(BaseModel):
    """Adapter-neutral output from an injected pipeline invoker."""

    agent_sql: Optional[str] = None
    final_sql: Optional[str] = None
    error_message: Optional[str] = None
    error_code: Optional[str] = None
    initial_error_code: Optional[str] = None
    healer_error_code: Optional[str] = None
    events: list[PipelineInvocationRecord] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("agent_sql", "final_sql", "error_message")
    @classmethod
    def _sanitize_text_fields(cls, value: Optional[str]) -> Optional[str]:
        return _bounded_text(value, 10000) if value else value

    @field_validator("error_code", "initial_error_code", "healer_error_code")
    @classmethod
    def _sanitize_error_codes(cls, value: Optional[str]) -> Optional[str]:
        return _bounded_text(value, 128) if value else value


class EvaluationResult(BaseModel):
    """Per-case deterministic evaluation outcome."""

    test_case_id: str
    difficulty: Optional[Literal["easy", "medium", "hard"]] = None
    passed: bool
    score: float = 0.0
    status: Literal["passed", "failed", "error", "skipped", "dry_run"] = "failed"
    issue_tags: list[str] = Field(default_factory=list)
    agent_sql: Optional[str] = None
    final_sql: Optional[str] = None
    ground_truth_artifact: Optional[SqlExecutionArtifact] = None
    agent_artifact: Optional[SqlExecutionArtifact] = None
    trace: list[PipelineInvocationRecord] = Field(default_factory=list)
    metrics: dict[str, float] = Field(default_factory=dict)
    message: Optional[str] = None
    # ``passed`` remains the complete evaluation contract for backwards
    # compatibility.  These orthogonal outcomes prevent post-SQL failures
    # (for example response formatting) from hiding SQL execution accuracy.
    text2sql_passed: Optional[bool] = None
    pipeline_end_to_end_passed: Optional[bool] = None

    @field_validator("agent_sql", "final_sql", "message")
    @classmethod
    def _sanitize_diagnostic_text(cls, value: Optional[str]) -> Optional[str]:
        return _bounded_text(value, 10000) if value else value


def _effective_duration(value: Any) -> Optional[float]:
    """Return a positive finite duration, or ``None`` if it is unusable."""

    if isinstance(value, bool):
        return None
    try:
        duration = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(duration) or duration <= 0:
        return None
    return duration


def _percentile(values: list[float], quantile: float) -> Optional[float]:
    """Calculate a deterministic linearly interpolated percentile."""

    if not values:
        return None
    ordered = sorted(values)
    position = (len(ordered) - 1) * quantile
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    fraction = position - lower
    return round(ordered[lower] + (ordered[upper] - ordered[lower]) * fraction, 3)


def _positive_count(value: Any) -> Optional[int]:
    """Parse a bounded non-negative counter from safe trace metadata."""

    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number) or number < 0 or number != int(number):
        return None
    return int(number)


def _record_timeout_count(record: PipelineInvocationRecord) -> int:
    """Return explicit timeout observations represented by one trace record.

    Timeout metadata is intentionally interpreted conservatively.  We count
    only a timeout status/code/flag (or an explicit counter), never a large
    duration.  This keeps old traces from being mislabelled as timeouts.
    """

    output = record.output_summary if isinstance(record.output_summary, dict) else {}
    input_summary = record.input_summary if isinstance(record.input_summary, dict) else {}
    sources = (output, input_summary)
    explicit_count: Optional[int] = None
    for source in sources:
        for key in ("timeout_count", "timeouts"):
            count = _positive_count(source.get(key))
            if count is not None:
                explicit_count = count
                if count > 0:
                    return count
        for key in ("timed_out", "timeout"):
            if source.get(key) is True:
                return 1

    status = str(record.status or "").strip().lower().replace("-", "_").replace(" ", "_")
    if status in {"timeout", "timed_out", "deadline_exceeded"}:
        return 1
    diagnostic_values = (
        record.error_code,
        output.get("error_code"),
        output.get("provider_code"),
        output.get("cause_type"),
    )
    if any("timeout" in str(value or "").lower() for value in diagnostic_values):
        return 1
    return explicit_count or 0


def _record_retry_count(record: PipelineInvocationRecord) -> Optional[int]:
    """Return best-effort retry count from explicit trace metadata.

    The preferred contract is ``retry_count``/``retries``.  When only a
    total ``attempts`` value exists, one initial attempt is excluded.  The
    ``#2`` stage suffix is the adapter's stable duplicate-span signal and is
    used only when no explicit counter is present.
    """

    output = record.output_summary if isinstance(record.output_summary, dict) else {}
    input_summary = record.input_summary if isinstance(record.input_summary, dict) else {}
    sources = (output, input_summary)
    for source in sources:
        for key in ("retry_count", "retries", "retry_attempts"):
            count = _positive_count(source.get(key))
            if count is not None:
                return count
        for key in ("retry", "retried"):
            if source.get(key) is True:
                return 1
            if source.get(key) is False:
                return 0
        for key in ("attempts", "total_attempts", "model_attempts"):
            attempts = _positive_count(source.get(key))
            if attempts is not None:
                return max(0, attempts - 1)
    match = re.search(r"#(\d+)$", str(record.stage or ""))
    if match:
        return max(0, int(match.group(1)) - 1)
    return None


def aggregate_stage_metrics(
    results: list[EvaluationResult],
) -> dict[str, StageLatency]:
    """Aggregate stage latency observations from per-case traces.

    A zero duration is the legacy ``PipelineInvocationRecord`` sentinel for
    an unmeasured stage and is therefore not counted.  Stage names are kept
    even when every value is missing/invalid, which makes a zero coverage
    visible in reports instead of silently dropping the stage.
    """

    durations: dict[str, list[float]] = {}
    covered_cases: dict[str, set[str]] = {}
    timeout_counts: dict[str, int] = {}
    retry_counts: dict[str, int] = {}
    retry_observed: set[str] = set()
    stage_names: set[str] = set()
    for result in results:
        seen_stages: set[str] = set()
        for record in result.trace:
            stage = str(record.stage or "unknown").strip() or "unknown"
            # ``PipelineTrace.stage_timings`` uses ``#2``/``#3`` to preserve
            # duplicate spans.  Reports aggregate those spans under the
            # logical stage while retaining each one in ``count``.
            stage = re.sub(r"#\d+$", "", stage)
            # The adapter's final_result record is a result sentinel, not a
            # pipeline stage.  Likewise, a generic event row has no stable
            # stage identity and should not pollute the latency table.
            if stage in {"final_result", "event"}:
                continue
            stage_names.add(stage)
            timeout_counts[stage] = timeout_counts.get(stage, 0) + _record_timeout_count(record)
            retry_count = _record_retry_count(record)
            if retry_count is not None:
                retry_observed.add(stage)
                retry_counts[stage] = retry_counts.get(stage, 0) + retry_count
            duration = _effective_duration(record.duration_ms)
            if duration is None:
                continue
            durations.setdefault(stage, []).append(duration)
            seen_stages.add(stage)
        for stage in seen_stages:
            covered_cases.setdefault(stage, set()).add(result.test_case_id)

    total_cases = len(results)
    return {
        stage: StageLatency(
            count=len(durations.get(stage, [])),
            coverage_count=len(covered_cases.get(stage, set())),
            coverage_rate=(
                len(covered_cases.get(stage, set())) / total_cases
                if total_cases else 0.0
            ),
            p50_ms=_percentile(durations.get(stage, []), 0.50),
            p95_ms=_percentile(durations.get(stage, []), 0.95),
            max_ms=(
                round(max(durations[stage]), 3)
                if durations.get(stage) else None
            ),
            timeout_count=timeout_counts.get(stage, 0),
            retry_count=retry_counts.get(stage) if stage in retry_observed else None,
        )
        for stage in sorted(stage_names)
    }


class EvaluationReport(BaseModel):  # pylint: disable=too-many-instance-attributes
    """Machine-readable report with stable list ordering and bounded fields."""

    report_version: str = "p1-evaluation-3"
    dataset_name: Optional[str] = None
    dataset_version: Optional[str] = None
    dataset_owner: Optional[str] = None
    runner_label: str = "default"
    # Explicitly identify what the runner measured.  This is deliberately
    # top-level so old reports can be loaded with the end-to-end default.
    evaluation_mode: Literal["sql_only", "end_to_end"] = "end_to_end"
    generated_at: Optional[datetime] = None
    results: list[EvaluationResult] = Field(default_factory=list)
    total_cases: int = 0
    passed_cases: int = 0
    failed_cases: int = 0
    error_cases: int = 0
    pass_rate: float = 0.0
    average_score: float = 0.0
    text2sql_cases: int = 0
    text2sql_passed_cases: int = 0
    text2sql_execution_accuracy: float = 0.0
    pipeline_end_to_end_success_rate: float = 0.0
    issue_tag_counts: dict[str, int] = Field(default_factory=dict)
    difficulty_breakdown: dict[str, dict[str, Any]] = Field(default_factory=dict)
    stage_metrics: dict[str, StageLatency] = Field(default_factory=dict)
    metadata: dict[str, Any] = Field(default_factory=dict)

    def finalize(self) -> "EvaluationReport":
        """Calculate summary fields from results."""

        self.results.sort(key=lambda item: item.test_case_id)  # pylint: disable=no-member
        self.total_cases = len(self.results)
        self.passed_cases = sum(1 for item in self.results if item.passed)
        self.error_cases = sum(1 for item in self.results if item.status == "error")
        self.failed_cases = self.total_cases - self.passed_cases
        self.pass_rate = self.passed_cases / self.total_cases if self.total_cases else 0.0
        self.average_score = (
            sum(item.score for item in self.results) / self.total_cases
            if self.total_cases else 0.0
        )
        text2sql_results = [
            item for item in self.results if item.text2sql_passed is not None
        ]
        self.text2sql_cases = len(text2sql_results)
        self.text2sql_passed_cases = sum(
            1 for item in text2sql_results if item.text2sql_passed
        )
        self.text2sql_execution_accuracy = (
            self.text2sql_passed_cases / self.text2sql_cases
            if self.text2sql_cases else 0.0
        )
        end_to_end_results = [
            item for item in self.results
            if item.pipeline_end_to_end_passed is not None
        ]
        self.pipeline_end_to_end_success_rate = (
            sum(1 for item in end_to_end_results if item.pipeline_end_to_end_passed)
            / len(end_to_end_results)
            if end_to_end_results else 0.0
        )
        counts: dict[str, int] = {}
        for result in self.results:
            for tag in result.issue_tags:
                counts[tag] = counts.get(tag, 0) + 1
        self.issue_tag_counts = dict(sorted(counts.items()))
        difficulty_counts: dict[str, dict[str, int]] = {}
        for result in self.results:
            difficulty = result.difficulty or "unknown"
            bucket = difficulty_counts.setdefault(
                difficulty, {"total": 0, "passed": 0, "not_passed": 0},
            )
            bucket["total"] += 1
            bucket["passed" if result.passed else "not_passed"] += 1
        self.difficulty_breakdown = {
            difficulty: {
                **bucket,
                "pass_rate": bucket["passed"] / bucket["total"],
                "not_pass_rate": bucket["not_passed"] / bucket["total"],
                "case_share": bucket["total"] / self.total_cases if self.total_cases else 0.0,
            }
            for difficulty, bucket in difficulty_counts.items()
        }
        self.stage_metrics = self._aggregate_stage_metrics()
        return self

    def _aggregate_stage_metrics(self) -> dict[str, StageLatency]:
        """Aggregate valid stage durations from every case trace.

        A trace may contain the same stage more than once (for example an
        analysis retry or a schema re-exploration round), so ``count`` is the
        number of observations while ``coverage_count`` is the number of
        distinct cases that supplied at least one valid observation.
        """

        return aggregate_stage_metrics(self.results)

    def json_bytes(self) -> bytes:
        """Serialize deterministically for artifact storage and comparisons."""

        payload = _redact_json(self.model_dump(mode="json", exclude_none=True))
        return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


class ComparisonReport(BaseModel):
    """Baseline/candidate delta report and optional regression gate."""

    report_version: str = "p0-comparison-1"
    baseline_label: str = "baseline"
    candidate_label: str = "candidate"
    baseline_pass_rate: float = 0.0
    candidate_pass_rate: float = 0.0
    pass_rate_delta: float = 0.0
    newly_passed: list[str] = Field(default_factory=list)
    regressions: list[str] = Field(default_factory=list)
    unchanged_passed: list[str] = Field(default_factory=list)
    unchanged_failed: list[str] = Field(default_factory=list)
    added_cases: list[str] = Field(default_factory=list)
    removed_cases: list[str] = Field(default_factory=list)
    fail_on_regression: bool = False
    regression_detected: bool = False

    @property
    def should_fail(self) -> bool:
        """Whether the requested gate should return a non-zero CLI status."""

        return self.fail_on_regression and self.regression_detected
