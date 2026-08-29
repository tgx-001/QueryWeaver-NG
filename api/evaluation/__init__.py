"""Offline Text2SQL evaluation primitives.

The package contains data contracts and deterministic helpers only.  It does
not create database connections or model clients; callers inject a pipeline
invoker and a read-only SQL runner.
"""

from .dataset import (
    DatasetValidationError,
    EvaluationDataset,
    EvaluationDatasetLoader,
    EvaluationDatasetMetadata,
)
from .models import (
    ComparisonReport,
    EvaluationReport,
    EvaluationResult,
    ExpectedOutcome,
    PipelineInvocation,
    PipelineInvocationRecord,
    StageLatency,
    SqlExecutionArtifact,
    SqlTestCase,
    aggregate_stage_metrics,
)
from .normalize import EquivalenceResult, compare_artifacts, normalize_value
from .trace_adapter import PipelineEventAdapter, adapt_pipeline_events, merge_stage_timings
from .compare import compare_reports
from .report import read_report, render_markdown_report, write_markdown_report, write_report
from .runner import EvaluationRunner, OnlinePipelineInvoker, PipelineInvoker, SqlRunner

__all__ = [
    "ComparisonReport",
    "DatasetValidationError",
    "EquivalenceResult",
    "EvaluationDataset",
    "EvaluationDatasetLoader",
    "EvaluationDatasetMetadata",
    "EvaluationReport",
    "EvaluationResult",
    "EvaluationRunner",
    "ExpectedOutcome",
    "PipelineEventAdapter",
    "PipelineInvocation",
    "PipelineInvocationRecord",
    "StageLatency",
    "SqlExecutionArtifact",
    "SqlTestCase",
    "aggregate_stage_metrics",
    "adapt_pipeline_events",
    "merge_stage_timings",
    "compare_artifacts",
    "compare_reports",
    "normalize_value",
    "OnlinePipelineInvoker",
    "PipelineInvoker",
    "SqlRunner",
    "read_report",
    "render_markdown_report",
    "write_markdown_report",
    "write_report",
]
