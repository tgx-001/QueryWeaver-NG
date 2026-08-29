"""Safe Pipeline V2 exception diagnostic contracts."""

import pytest

from api.model_errors import ModelRateLimitError
from api.observability import create_execution_context
from api.pipeline_v2.diagnostics import safe_error_diagnostics
from api.pipeline_v2.models import PipelineError, StageResult
from api.pipeline_v2.orchestrator import PipelineOrchestrator


pytestmark = pytest.mark.unit


def test_diagnostics_are_allow_listed_and_never_copy_exception_message():
    cause = ModelRateLimitError(status_code=429)
    error = PipelineError(
        code="analysis_failed",
        stage="analysis",
        retryable=False,
        public_message="SQL analysis failed",
        cause=cause,
    )

    diagnostics = safe_error_diagnostics(error)

    assert diagnostics == {
        "cause_type": "ModelRateLimitError",
        "retryable": True,
        "provider_code": "model_rate_limited",
        "status_code": 429,
    }
    serialized = repr(diagnostics)
    assert "api_key" not in serialized
    assert "http" not in serialized


def test_unsafe_provider_code_is_dropped():
    error = RuntimeError("token=secret at https://provider.example")
    error.provider_code = "https://provider.example/error?token=secret"
    error.status_code = 503

    diagnostics = safe_error_diagnostics(error)

    assert diagnostics == {
        "cause_type": "RuntimeError",
        "retryable": True,
        "status_code": 503,
    }


@pytest.mark.asyncio
async def test_orchestrator_stage_trace_records_only_safe_cause_metadata():
    class FailedStage:
        name = "analysis"

        async def run(self, _context, _value):
            cause = ModelRateLimitError(status_code=429)
            return StageResult.failed(
                PipelineError(
                    code="analysis_failed",
                    stage=self.name,
                    retryable=False,
                    public_message="SQL analysis failed",
                    cause=cause,
                ),
                stage=self.name,
            )

    context = create_execution_context("u", "g", request_id="safe-diagnostic")
    result = await PipelineOrchestrator([FailedStage()]).run(context, object())

    assert result.final_result.status == "failed"
    metadata = context.trace.stages[0].metadata
    assert metadata["cause_type"] == "ModelRateLimitError"
    assert metadata["provider_code"] == "model_rate_limited"
    assert metadata["status_code"] == 429
    assert metadata["retryable"] is True
    assert "message" not in metadata

