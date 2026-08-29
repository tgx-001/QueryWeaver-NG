"""RelevancyAgent retry, fail-open and structured-output contract tests."""

import asyncio
import json

import pytest

from api.agents import relevancy_agent as relevancy_module
from api.agents.utils import MODEL_TOTAL_ATTEMPTS
from api.model_errors import ModelTimeoutError

pytestmark = pytest.mark.unit


def _valid_response(status="On-topic"):
    return json.dumps({
        "status": status,
        "reason": "The question asks for data in the database.",
        "suggestions": [],
    })


@pytest.mark.asyncio
async def test_relevancy_retries_parse_failure_with_feedback(monkeypatch):
    responses = ["not json"] * (MODEL_TOTAL_ATTEMPTS - 1) + [_valid_response()]
    calls = []
    delays = []

    async def fake_completion(messages, *_args, **kwargs):
        calls.append(([dict(message) for message in messages], dict(kwargs)))
        return responses.pop(0)

    async def fake_sleep(delay):
        delays.append(delay)

    monkeypatch.setattr(relevancy_module, "run_completion", fake_completion)
    monkeypatch.setattr(relevancy_module.asyncio, "sleep", fake_sleep)

    agent = relevancy_module.RelevancyAgent([], [])
    result = await agent.get_answer("How many orders?", {"tables": ["orders"]})

    assert result["status"] == "On-topic"
    assert len(calls) == MODEL_TOTAL_ATTEMPTS
    assert delays == [1.0, 2.0, 4.0]
    assert all(call[1]["application_retries"] is False for call in calls)
    assert all(call[1]["response_format"] is relevancy_module.RelevancyResponse for call in calls)
    assert "failed validation" in calls[1][0][-1]["content"]


@pytest.mark.asyncio
async def test_relevancy_fail_open_after_request_errors(monkeypatch):
    calls = []
    delays = []

    async def failing_completion(*_args, **_kwargs):
        calls.append(True)
        raise ModelTimeoutError()

    async def fake_sleep(delay):
        delays.append(delay)

    monkeypatch.setattr(relevancy_module, "run_completion", failing_completion)
    monkeypatch.setattr(relevancy_module.asyncio, "sleep", fake_sleep)

    agent = relevancy_module.RelevancyAgent([], [])
    result = await agent.get_answer("How many orders?", {"tables": ["orders"]})

    assert result["status"] == "On-topic"
    assert "degraded/fail-open" in result["reason"]
    assert len(calls) == MODEL_TOTAL_ATTEMPTS
    assert delays == [1.0, 2.0, 4.0]


@pytest.mark.asyncio
async def test_relevancy_cancellation_is_not_degraded_or_retried(monkeypatch):
    calls = []

    async def cancelled(*_args, **_kwargs):
        calls.append(True)
        raise asyncio.CancelledError()

    monkeypatch.setattr(relevancy_module, "run_completion", cancelled)
    agent = relevancy_module.RelevancyAgent([], [])

    with pytest.raises(asyncio.CancelledError):
        await agent.get_answer("How many orders?", {"tables": ["orders"]})
    assert calls == [True]
