"""统一 OpenAI-compatible 模型端点配置测试。"""

import asyncio
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import BaseModel

import api.config as config_module
from api.agents import relevancy_agent as relevancy_module
from api.agents import utils as agent_utils
from api.config import (
    Config,
    EmbeddingsModel,
    openai_compatible_model,
    resolve_model_configuration,
)
from api.core.errors import InvalidArgumentError
from api.model_errors import (
    ModelAuthenticationError,
    ModelQuotaError,
    ModelServiceError,
    ModelRateLimitError,
    ModelTimeoutError,
    classify_model_error,
)
from api.core.pipeline import validate_custom_model


pytestmark = pytest.mark.unit


def test_litellm_remote_cost_map_is_disabled_before_import():
    assert os.environ["LITELLM_LOCAL_MODEL_COST_MAP"].lower() == "true"


def test_pipeline_v2_timeout_defaults_are_documented_separately_from_sql():
    """Keep the three V2 budgets explicit while preserving the SQL budget."""

    assert Config.SCHEMA_RETRIEVAL_TIMEOUT_SECONDS > 0
    assert Config.ANALYSIS_TIMEOUT_SECONDS > 0
    assert Config.RESPONSE_TIMEOUT_SECONDS > 0
    assert Config.QUERY_TIMEOUT_SECONDS > 0

    example = (Path(__file__).resolve().parents[2] / ".env.example").read_text(
        encoding="utf-8"
    )
    assert "SCHEMA_RETRIEVAL_TIMEOUT_SECONDS=90" in example
    assert "ANALYSIS_TIMEOUT_SECONDS=90" in example
    assert "RESPONSE_TIMEOUT_SECONDS=60" in example


def test_qwen3_simple_task_disables_thinking_without_extra_user_config():
    assert agent_utils.non_reasoning_completion_options(
        "router/qwen3.7-flash"
    ) == {"extra_body": {"enable_thinking": False}}


@pytest.mark.parametrize("model", ["qwen-plus", "deepseek-chat", "gpt-4.1"])
def test_non_qwen3_models_do_not_receive_vendor_extension(model):
    assert agent_utils.non_reasoning_completion_options(model) == {}


def test_simple_task_thinking_override_can_be_disabled():
    assert agent_utils.non_reasoning_completion_options(
        "qwen3.7-flash", enabled=False
    ) == {}


@pytest.mark.asyncio
async def test_relevancy_agent_sends_bounded_non_thinking_qwen3_request(
    monkeypatch,
):
    captured = {}

    async def fake_run_completion(*_args, **kwargs):
        captured.update(kwargs)
        return '{"status":"On-topic","reason":"database query","suggestions":[]}'

    monkeypatch.setattr(relevancy_module, "run_completion", fake_run_completion)
    monkeypatch.setattr(Config, "LLM_MODEL", "qwen3.7-flash")
    monkeypatch.setattr(Config, "RELEVANCY_MAX_TOKENS", 256)
    monkeypatch.setattr(Config, "RELEVANCY_DISABLE_THINKING", True)

    agent = relevancy_module.RelevancyAgent([], [])
    result = await agent.get_answer("How many orders?", {"tables": ["orders"]})

    assert result["status"] == "On-topic"
    assert captured["max_tokens"] == 256
    assert captured["timeout"] == Config.RELEVANCY_TIMEOUT_SECONDS
    assert captured["extra_body"] == {"enable_thinking": False}


def test_shared_endpoint_requires_key_and_base_only_once():
    resolved = resolve_model_configuration({
        "LLM_API_KEY": "placeholder-key",
        "LLM_BASE_URL": "https://gateway.example/v1",
        "LLM_MODEL": "qwen-plus",
        "EMBEDDING_MODEL": "text-embedding-v4",
    })

    assert resolved.llm_model == "qwen-plus"
    assert resolved.completion_model == "openai/qwen-plus"
    assert resolved.embedding_model == "text-embedding-v4"
    assert resolved.embedding_api_key == "placeholder-key"
    assert resolved.embedding_base_url == "https://gateway.example/v1"


def test_embedding_endpoint_can_override_llm_endpoint():
    resolved = resolve_model_configuration({
        "LLM_API_KEY": "placeholder-deepseek-key",
        "LLM_BASE_URL": "https://api.deepseek.example/v1",
        "LLM_MODEL": "deepseek-chat",
        "EMBEDDING_API_KEY": "placeholder-dashscope-key",
        "EMBEDDING_BASE_URL": "https://dashscope.example/v1",
        "EMBEDDING_MODEL": "text-embedding-v4",
        "EMBEDDING_DIMENSIONS": "768",
        "EMBEDDING_BATCH_SIZE": "8",
    })

    assert resolved.embedding_api_key == "placeholder-dashscope-key"
    assert resolved.embedding_base_url == "https://dashscope.example/v1"
    assert resolved.embedding_dimensions == 768
    assert resolved.embedding_batch_size == 8


def test_model_ids_with_slashes_are_preserved_as_endpoint_model_ids():
    resolved = resolve_model_configuration({
        "LLM_API_KEY": "placeholder-key",
        "LLM_BASE_URL": "https://router.example/v1",
        "LLM_MODEL": "qwen/qwen3-coder",
        "EMBEDDING_MODEL": "qwen/qwen3-embedding",
    })

    assert resolved.llm_model == "qwen/qwen3-coder"
    assert resolved.completion_model == "openai/qwen/qwen3-coder"
    assert resolved.embedding_model == "qwen/qwen3-embedding"


def test_legacy_dashscope_configuration_is_migrated():
    resolved = resolve_model_configuration({
        "LLM_PROVIDER": "dashscope",
        "DASHSCOPE_API_KEY": "placeholder-dashscope-key",
        "DASHSCOPE_API_BASE": "https://dashscope.example/v1",
        "COMPLETION_MODEL": "dashscope/qwen-max",
        "EMBEDDING_PROVIDER": "dashscope",
        "EMBEDDING_MODEL": "dashscope/text-embedding-v4",
    })

    assert resolved.llm_model == "qwen-max"
    assert resolved.llm_base_url == "https://dashscope.example/v1"
    assert resolved.embedding_model == "text-embedding-v4"
    assert resolved.embedding_api_key == "placeholder-dashscope-key"


def test_no_configuration_keeps_offline_import_defaults():
    resolved = resolve_model_configuration({})

    assert resolved.llm_api_key == ""
    assert resolved.llm_base_url == "https://api.openai.com/v1"
    assert resolved.llm_model == "gpt-4.1"
    assert resolved.embedding_model == "text-embedding-3-small"


@pytest.mark.parametrize(
    ("environment", "message"),
    [
        ({"LLM_API_KEY": "placeholder-key"}, "LLM_BASE_URL"),
        (
            {
                "LLM_API_KEY": "placeholder-key",
                "LLM_BASE_URL": "not-a-url",
                "LLM_MODEL": "qwen-plus",
                "EMBEDDING_MODEL": "text-embedding-v4",
            },
            "LLM_BASE_URL",
        ),
        (
            {
                "LLM_API_KEY": "placeholder-key",
                "LLM_BASE_URL": "https://gateway.example/v1",
                "LLM_MODEL": "qwen-plus",
                "EMBEDDING_MODEL": "text-embedding-v4",
                "EMBEDDING_DIMENSIONS": "zero",
            },
            "EMBEDDING_DIMENSIONS",
        ),
        (
            {
                "LLM_API_KEY": "placeholder-key",
                "LLM_BASE_URL": "https://gateway.example/v1",
                "LLM_MODEL": "qwen-plus",
                "EMBEDDING_MODEL": "text-embedding-v4",
                "LLM_STRUCTURED_OUTPUT_MODE": "xml",
            },
            "LLM_STRUCTURED_OUTPUT_MODE",
        ),
        (
            {
                "LLM_API_KEY": "placeholder-key",
                "LLM_BASE_URL": "https://gateway.example/v1",
                "LLM_MODEL": "qwen-plus",
                "EMBEDDING_MODEL": "text-embedding-v4",
                "MEMORY_RERANKER": "openai",
            },
            "MEMORY_RERANKER",
        ),
    ],
)
def test_invalid_configuration_fails_fast_without_secret_values(environment, message):
    with pytest.raises(ValueError, match=message) as error:
        resolve_model_configuration(environment)
    assert "placeholder-key" not in str(error.value)


@pytest.mark.parametrize(
    "model",
    ["qwen-plus", "deepseek-chat", "openai/gpt-4.1", "qwen/qwen3-coder"],
)
def test_custom_model_validation_accepts_raw_endpoint_model_ids(model):
    validate_custom_model(model)


@pytest.mark.parametrize("model", ["   ", "qwen\nplus", "x" * 201])
def test_custom_model_validation_rejects_unsafe_values(model):
    with pytest.raises(InvalidArgumentError, match="Invalid model name"):
        validate_custom_model(model)


@pytest.mark.asyncio
async def test_completion_call_uses_configured_compatible_endpoint(monkeypatch):
    captured = {}

    async def fake_completion(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="ok"))]
        )

    monkeypatch.setattr(agent_utils, "acompletion", fake_completion)
    monkeypatch.setattr(Config, "LLM_MODEL", "qwen-plus")
    monkeypatch.setattr(Config, "LLM_API_KEY", "placeholder-key")
    monkeypatch.setattr(Config, "LLM_BASE_URL", "https://gateway.example/v1")

    result = await agent_utils.run_completion([{"role": "user", "content": "test"}])

    assert result == "ok"
    assert captured["model"] == "openai/qwen-plus"
    assert captured["api_key"] == "placeholder-key"
    assert captured["api_base"] == "https://gateway.example/v1"
    assert captured["timeout"] == Config.LLM_REQUEST_TIMEOUT_SECONDS
    assert captured["max_retries"] == 0


@pytest.mark.asyncio
async def test_completion_request_can_override_key_and_raw_model(monkeypatch):
    captured = {}

    async def fake_completion(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="ok"))]
        )

    monkeypatch.setattr(agent_utils, "acompletion", fake_completion)
    monkeypatch.setattr(Config, "LLM_BASE_URL", "https://gateway.example/v1")

    await agent_utils.run_completion(
        [{"role": "user", "content": "test"}],
        custom_model="router/model-name",
        custom_api_key="placeholder-override-key",
    )

    assert captured["model"] == "openai/router/model-name"
    assert captured["api_key"] == "placeholder-override-key"


@pytest.mark.asyncio
async def test_completion_has_cancellable_application_timeout(monkeypatch):
    async def never_returns(**_kwargs):
        await asyncio.Event().wait()

    async def no_wait(_delay):
        return None

    monkeypatch.setattr(agent_utils, "acompletion", never_returns)
    monkeypatch.setattr(agent_utils.asyncio, "sleep", no_wait)
    monkeypatch.setattr(Config, "LLM_REQUEST_TIMEOUT_SECONDS", 0.01)

    with pytest.raises(ModelTimeoutError):
        await agent_utils.run_completion(
            [{"role": "user", "content": "test"}]
        )


@pytest.mark.asyncio
async def test_completion_retries_timeout_with_exponential_backoff(monkeypatch):
    calls = []
    delays = []

    async def timeout_completion(**kwargs):
        calls.append(kwargs)
        raise ModelTimeoutError()

    async def fake_sleep(delay):
        delays.append(delay)

    monkeypatch.setattr(agent_utils, "acompletion", timeout_completion)
    monkeypatch.setattr(agent_utils.asyncio, "sleep", fake_sleep)

    with pytest.raises(ModelTimeoutError):
        await agent_utils.run_completion(
            [{"role": "user", "content": "test"}]
        )

    assert len(calls) == agent_utils.MODEL_TOTAL_ATTEMPTS
    assert delays == [1.0, 2.0, 4.0]
    assert all(call["max_retries"] == 0 for call in calls)


@pytest.mark.asyncio
async def test_completion_retries_retryable_service_error(monkeypatch):
    calls = []
    delays = []

    async def service_error(**_kwargs):
        calls.append(True)
        raise ModelServiceError(status_code=503)

    async def fake_sleep(delay):
        delays.append(delay)

    monkeypatch.setattr(agent_utils, "acompletion", service_error)
    monkeypatch.setattr(agent_utils.asyncio, "sleep", fake_sleep)

    with pytest.raises(ModelServiceError):
        await agent_utils.run_completion(
            [{"role": "user", "content": "test"}]
        )

    assert len(calls) == agent_utils.MODEL_TOTAL_ATTEMPTS
    assert delays == [1.0, 2.0, 4.0]


@pytest.mark.asyncio
async def test_completion_propagates_cancelled_error_without_retry(monkeypatch):
    calls = []

    async def cancelled(**_kwargs):
        calls.append(True)
        raise asyncio.CancelledError()

    monkeypatch.setattr(agent_utils, "acompletion", cancelled)

    with pytest.raises(asyncio.CancelledError):
        await agent_utils.run_completion(
            [{"role": "user", "content": "test"}]
        )

    assert calls == [True]


def test_model_retry_budget_includes_attempts_and_backoff():
    assert agent_utils.model_retry_budget_seconds(20) == 87


@pytest.mark.asyncio
async def test_completion_classifies_free_tier_exhaustion(monkeypatch):
    async def quota_error(**_kwargs):
        raise RuntimeError(
            "AllocationQuota.FreeTierOnly: Free quota exhausted"
        )

    monkeypatch.setattr(agent_utils, "acompletion", quota_error)

    with pytest.raises(ModelQuotaError) as error:
        await agent_utils.run_completion(
            [{"role": "user", "content": "test"}]
        )

    assert "额度已耗尽" in error.value.public_message
    assert "FreeTierOnly" not in error.value.public_message


@pytest.mark.parametrize(
    ("message", "status_code", "expected"),
    [
        ("Incorrect API key", 401, ModelAuthenticationError),
        ("Too many requests", 429, ModelRateLimitError),
        ("Free allocated quota exceeded", 403, ModelQuotaError),
    ],
)
def test_model_error_classification(message, status_code, expected):
    exc = RuntimeError(message)
    exc.status_code = status_code

    assert isinstance(classify_model_error(exc), expected)


def test_embedding_adapter_uses_compatible_endpoint_and_batches(monkeypatch):
    calls = []

    def fake_embedding(**kwargs):
        calls.append(kwargs)
        items = kwargs["input"]
        if isinstance(items, str):
            items = [items]
        return SimpleNamespace(
            data=[{"embedding": [float(index), 0.5]} for index, _ in enumerate(items)]
        )

    monkeypatch.setattr(config_module, "embedding", fake_embedding)
    model = EmbeddingsModel(
        model_name="text-embedding-v4",
        api_base="https://gateway.example/v1",
        api_key="placeholder-key",
        dimensions=1024,
        batch_size=10,
    )

    result = model.embed([f"text-{index}" for index in range(21)])

    assert len(result) == 21
    assert [len(call["input"]) for call in calls] == [10, 10, 1]
    for call in calls:
        assert call["model"] == "openai/text-embedding-v4"
        assert call["api_base"] == "https://gateway.example/v1"
        assert call["api_key"] == "placeholder-key"
        assert call["encoding_format"] == "float"
        assert call["timeout"] == Config.EMBEDDING_REQUEST_TIMEOUT_SECONDS
        assert call["dimensions"] == 1024
        assert call["allowed_openai_params"] == ["dimensions"]


def test_embedding_adapter_omits_dimensions_when_not_configured(monkeypatch):
    captured = {}

    def fake_embedding(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(data=[{"embedding": [0.1, 0.2]}])

    monkeypatch.setattr(config_module, "embedding", fake_embedding)
    model = EmbeddingsModel(
        model_name="custom-embedding-model",
        api_base="https://gateway.example/v1",
        api_key="placeholder-key",
    )

    assert model.embed("hello") == [[0.1, 0.2]]
    assert "dimensions" not in captured
    assert "allowed_openai_params" not in captured


def test_openai_compatible_model_does_not_reinterpret_slashes():
    assert openai_compatible_model("openai/gpt-4.1") == "openai/openai/gpt-4.1"


@pytest.mark.asyncio
async def test_json_object_mode_injects_schema_for_compatible_endpoints(monkeypatch):
    captured = {}

    class ExpectedResponse(BaseModel):
        answer: str

    async def fake_completion(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content='{"answer":"ok"}'))]
        )

    monkeypatch.setattr(agent_utils, "acompletion", fake_completion)
    monkeypatch.setattr(Config, "LLM_MODEL", "qwen-plus")
    monkeypatch.setattr(Config, "LLM_API_KEY", "placeholder-key")
    monkeypatch.setattr(Config, "LLM_BASE_URL", "https://gateway.example/v1")
    monkeypatch.setattr(Config, "LLM_STRUCTURED_OUTPUT_MODE", "json_object")

    await agent_utils.run_completion(
        [{"role": "user", "content": "answer"}],
        response_format=ExpectedResponse,
    )

    assert captured["response_format"] == {"type": "json_object"}
    assert "JSON Schema" in captured["messages"][0]["content"]
    assert '"answer"' in captured["messages"][0]["content"]
