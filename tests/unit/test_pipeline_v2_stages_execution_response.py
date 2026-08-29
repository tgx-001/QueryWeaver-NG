"""Contract tests for Pipeline V2 execution/healing and response stages."""

import asyncio
import threading

import pytest

from api.agents import healer_agent
from api.capabilities import QueryRows, SqlExecutionError
from api.observability import create_execution_context
from api.pipeline_v2 import (
    BufferedDeliveryEventSink,
    DatabaseContext,
    PipelineOutput,
    PipelineState,
    QueryInput,
    ResponseAndPersistenceStage,
    SqlCandidate,
    SqlExecutionAndHealingStage,
    StageResult,
)


def make_state(
    *,
    sql: str = "SELECT id FROM orders",
    dialect: str = "postgresql",
    terminal: str = "none",
    rows=None,
):
    query = QueryInput(
        request_id="request-a3",
        user_id="user-1",
        graph_id="sales",
        question="show orders",
    )
    state = PipelineState(
        query,
        namespaced_graph_id="user-1_sales",
        database_context=DatabaseContext(
            "sales", dialect, "opaque-ref", dialect=dialect,
        ),
        sql_candidate=SqlCandidate(sql=sql, dialect=dialect, confidence=0.8),
        business_terminal=terminal,
        terminal_message=("Please clarify the date range" if terminal == "followup" else None),
    )
    return state.evolve(query_results=rows) if rows is not None else state


def context():
    return create_execution_context("user-1", "sales", request_id="request-a3")


class FakeRunner:
    def __init__(self, *, fail_initial=True, rows=None):
        self.fail_initial = fail_initial
        self.rows = [{"id": 1}] if rows is None else rows
        self.calls = []

    async def execute(self, sql, *, timeout_seconds=None, max_rows=None):
        del timeout_seconds, max_rows
        self.calls.append(sql)
        if self.fail_initial and sql == "SELECT id FROM orders":
            raise SqlExecutionError(
                "query_execution_failed", True, "SQL execution failed",
            )
        return self.rows


class FakeHealer:
    def __init__(self, healed_sql="SELECT id FROM orders_fixed", *, succeed=True):
        self.healed_sql = healed_sql
        self.succeed = succeed
        self.calls = []

    async def heal_and_execute(
        self, initial_sql, initial_error, execute_sql_func, **kwargs,
    ):
        self.calls.append((initial_sql, initial_error, kwargs))
        try:
            rows = await execute_sql_func(self.healed_sql)
        except Exception:  # pylint: disable=broad-exception-caught
            return {
                "success": False,
                "sql_query": self.healed_sql,
                "query_results": None,
                "attempts": 1,
            }
        return {
            "success": self.succeed,
            "sql_query": self.healed_sql,
            "query_results": rows if self.succeed else None,
            "attempts": 1,
        }


def allow_guard(sql, database_type, phase="generated", policy=None):
    del sql, database_type, policy
    return {
        "enabled": True,
        "mode": "enforce",
        "phase": phase,
        "status": "passed",
        "allowed": True,
        "inspection": {"signature": "sig", "core_signature": "core"},
    }


async def test_pipeline_output_has_explicit_authorized_boundary():
    output = PipelineOutput(
        sql="SELECT secret FROM orders",
        results=({"secret": "value"},),
        ai_response="one row",
        confidence=0.9,
    )
    assert "SELECT secret" not in repr(output)
    assert "secret FROM" not in str(output.to_dict())
    assert "value" not in str(output.to_dict())
    delivered = output.authorized_dict()
    assert delivered["sql"] == "SELECT secret FROM orders"
    assert delivered["results"] == [{"secret": "value"}]


@pytest.mark.parametrize("dialect", ["postgresql", "mysql", "snowflake"])
async def test_execution_success_truncation_and_response(dialect):
    rows = QueryRows([{"id": 1}], truncated=True, row_limit=1)
    runner = FakeRunner(fail_initial=False, rows=rows)
    sink = BufferedDeliveryEventSink()
    state = make_state(dialect=dialect)
    execution = SqlExecutionAndHealingStage(
        runner, delivery_sink=sink, max_rows=1,
    )
    executed = await execution.run(context(), state)
    assert executed.status == "success"
    assert executed.value.query_results.truncated is True
    assert [event.type for event in sink.events] == [
        "reasoning_step", "query_result", "result_truncated",
    ]

    response_sink = BufferedDeliveryEventSink()
    formatted = await ResponseAndPersistenceStage(
        lambda *_args: "There is one order.", delivery_sink=response_sink,
    ).run(context(), executed.value)
    assert formatted.status == "success"
    assert formatted.value.ai_response == "There is one order."
    assert formatted.value.result_truncated is True
    assert formatted.value.result_row_limit == 1
    assert [event.type for event in response_sink.events] == [
        "reasoning_step", "ai_response",
    ]
    assert sink.events[-1].payload["message"] == (
        "Query returned more rows than the configured limit; "
        "showing the first 1 rows."
    )


async def test_empty_rows_do_not_emit_legacy_query_result_event():
    runner = FakeRunner(fail_initial=False, rows=QueryRows())
    sink = BufferedDeliveryEventSink()
    result = await SqlExecutionAndHealingStage(
        runner, delivery_sink=sink,
    ).run(context(), make_state())
    assert result.status == "success"
    assert [event.type for event in sink.events] == ["reasoning_step"]


async def test_execution_failure_heals_with_same_runner_and_rechecks_governance():
    runner = FakeRunner()
    healer = FakeHealer()
    sink = BufferedDeliveryEventSink()
    result = await SqlExecutionAndHealingStage(
        runner, healer=healer, governance_guard=allow_guard, delivery_sink=sink,
    ).run(context(), make_state())

    assert result.status == "success"
    assert runner.calls == ["SELECT id FROM orders", "SELECT id FROM orders_fixed"]
    assert healer.calls
    assert result.value.sql_candidate.source == "healed"
    assert result.value.sql_candidate.signature == "sig"
    assert result.value.execution_error_code is None
    assert [event.type for event in sink.events] == [
        "reasoning_step", "reasoning_step", "sql_governance",
        "sql_governance", "healing_success", "query_result",
    ]
    assert sink.events[-2].payload["healed_sql"] == "SELECT id FROM orders_fixed"
    assert sink.events[4].payload["message"] == (
        "✅ Query healed and executed successfully after 1 attempt(s)"
    )


async def test_healing_failure_uses_legacy_message_without_private_error():
    runner = FakeRunner()
    sink = BufferedDeliveryEventSink()
    result = await SqlExecutionAndHealingStage(
        runner,
        healer=FakeHealer("SELECT id FROM orders_fixed", succeed=False),
        delivery_sink=sink,
    ).run(context(), make_state())
    assert result.value.execution_error_code == "healing_failed"
    failure = next(event for event in sink.events if event.type == "healing_failed")
    assert failure.payload["message"] == "❌ Failed to heal query after 1 attempt(s)"
    assert "final_error" not in failure.payload


async def test_healer_timeout_preserves_initial_mysql_error_code():
    class SyntaxRunner(FakeRunner):
        async def execute(self, sql, *, timeout_seconds=None, max_rows=None):
            del timeout_seconds, max_rows
            self.calls.append(sql)
            raise SqlExecutionError(
                "mysql_1064", False, "SQL execution failed",
            )

    class TimeoutHealer:
        async def heal_and_execute(self, *_args, **_kwargs):
            raise asyncio.TimeoutError

    sink = BufferedDeliveryEventSink()
    result = await SqlExecutionAndHealingStage(
        SyntaxRunner(), healer=TimeoutHealer(), delivery_sink=sink,
    ).run(context(), make_state())

    assert result.status == "success"
    assert result.value.initial_error_code == "mysql_1064"
    assert result.value.healer_error_code == "query_timeout"
    assert result.value.execution_error_code == "mysql_1064"
    failed = next(event for event in sink.events if event.type == "healing_failed")
    assert failed.payload["initial_error_code"] == "mysql_1064"
    assert failed.payload["healer_error_code"] == "query_timeout"
    assert failed.payload["execution_error_code"] == "mysql_1064"

    output = await ResponseAndPersistenceStage().run(context(), result.value)
    assert output.value.initial_error_code == "mysql_1064"
    assert output.value.healer_error_code == "query_timeout"


async def test_response_does_not_mutate_immutable_state_output_slot():
    state = make_state().evolve(query_results=QueryRows([{"id": 1}]))
    result = await ResponseAndPersistenceStage(lambda *_args: "formatted").run(
        context(), state,
    )
    assert result.status == "success"
    assert state.final_output is None
    assert result.value.is_valid is True


async def test_execution_and_formatter_errors_keep_translatable_sql_valid():
    runner = FakeRunner()
    executed = await SqlExecutionAndHealingStage(runner).run(context(), make_state())
    assert executed.value.sql_candidate is not None
    assert executed.value.execution_error_code == "healer_unavailable"
    failed_execution = await ResponseAndPersistenceStage().run(context(), executed.value)
    assert failed_execution.value.is_valid is True

    async def slow_formatter(*_args):
        await asyncio.sleep(0.1)

    failed_formatter = await ResponseAndPersistenceStage(
        slow_formatter, timeout_seconds=0.001,
    ).run(context(), make_state().evolve(query_results=QueryRows([{"id": 1}])))
    assert failed_formatter.value.is_valid is True


async def test_healed_destructive_candidate_is_guarded_before_runner():
    runner = FakeRunner()

    def reject_destructive(sql, database_type, phase="generated", policy=None):
        del database_type, policy
        if phase == "healed" and sql.startswith("DELETE"):
            return {
                "enabled": True, "mode": "enforce", "phase": phase,
                "status": "rejected", "allowed": False,
                "stable_error_code": "sql_governance_violation",
                "inspection": {"signature": "sig", "core_signature": "core"},
            }
        return allow_guard(sql, "postgresql", phase)

    result = await SqlExecutionAndHealingStage(
        runner,
        healer=FakeHealer("DELETE FROM orders"),
        governance_guard=reject_destructive,
    ).run(context(), make_state())
    assert result.status == "success"
    assert result.value.execution_error_code == "sql_governance_violation"
    assert runner.calls == ["SELECT id FROM orders"]


async def test_final_healed_governance_rejection_is_terminal_and_safe():
    runner = FakeRunner()

    def reject_final(sql, database_type, phase="generated", policy=None):
        del sql, database_type, policy
        if phase == "healed_final":
            return {
                "enabled": True, "mode": "enforce", "phase": phase,
                "status": "rejected", "allowed": False,
                "stable_error_code": "sql_too_long",
                "inspection": {"signature": "final", "core_signature": "core"},
            }
        return allow_guard("", "postgresql", phase)

    result = await SqlExecutionAndHealingStage(
        runner, healer=FakeHealer(), governance_guard=reject_final,
    ).run(context(), make_state())
    assert result.value.business_terminal == "governance_rejected"
    assert result.value.terminal_message == "SQL governance policy rejected the healed query"
    assert result.value.governance_summary["signature"] == "final"

    output = await ResponseAndPersistenceStage().run(context(), result.value)
    assert output.value.is_valid is False
    assert output.value.error_code == "sql_too_long"
    assert "SELECT id FROM orders_fixed" not in str(output.value.to_dict())


async def test_missing_healer_is_fail_closed_and_response_skips_formatter():
    runner = FakeRunner()
    formatted = []

    def formatter(*_args):
        formatted.append(True)
        return "must not be called"

    result = await SqlExecutionAndHealingStage(runner).run(context(), make_state())
    assert result.value.execution_error_code == "healer_unavailable"
    output = await ResponseAndPersistenceStage(formatter).run(context(), result.value)
    assert output.value.error_code == "healer_unavailable"
    assert formatted == []


@pytest.mark.parametrize(
    ("terminal", "message", "valid"),
    [
        ("followup", "Please clarify the date range", False),
        ("governance_rejected", "SQL governance policy rejected the query", False),
        ("demo_write_blocked", "Destructive operation not allowed on demo graphs", True),
        ("confirmation", "Confirm the operation", True),
    ],
)
async def test_terminal_states_build_output_without_duplicate_delivery(terminal, message, valid):
    state = make_state(terminal=terminal).evolve(terminal_message=message)
    sink = BufferedDeliveryEventSink()
    result = await ResponseAndPersistenceStage(delivery_sink=sink).run(context(), state)
    assert result.status == "success"
    assert result.value.ai_response == message
    assert result.value.is_valid is valid
    assert sink.events == ()


async def test_formatter_failure_does_not_persist_and_persistence_failure_is_warning():
    state = (make_state().evolve(query_results=QueryRows([{"id": 1}])) )
    persisted = []

    async def persist(*_args, **_kwargs):
        persisted.append(True)
        raise RuntimeError("secret=do-not-publish")

    output = await ResponseAndPersistenceStage(
        lambda *_args: "formatted",
        persistence=persist,
        delivery_sink=BufferedDeliveryEventSink(),
    ).run(context(), state.evolve(memory_tool=object()))
    assert output.status == "success"
    assert output.value.ai_response == "formatted"
    assert persisted == [True]

    formatter_called = []

    def broken(*_args):
        formatter_called.append(True)
        raise RuntimeError("formatter secret")

    failed = await ResponseAndPersistenceStage(broken).run(context(), state)
    assert failed.status == "success"
    assert failed.value.error_code == "response_format_failed"
    assert formatter_called == [True]


async def test_healer_agent_supports_async_and_sync_execute_callbacks(monkeypatch):
    async def completion(*_args, **_kwargs):
        return '{"sql_query": "SELECT 1"}'

    monkeypatch.setattr(healer_agent, "run_completion", completion)
    async_calls = []

    async def async_execute(sql):
        async_calls.append(sql)
        return QueryRows([{"ok": 1}])

    result = await healer_agent.HealerAgent(max_healing_attempts=1).heal_and_execute(
        "SELECT broken", "query failed", async_execute,
    )
    assert result["success"] is True
    assert async_calls == ["SELECT 1"]

    sync_calls = []

    def sync_execute(sql):
        sync_calls.append(sql)
        return QueryRows([{"ok": 1}])

    result = await healer_agent.HealerAgent(max_healing_attempts=1).heal_and_execute(
        "SELECT broken", "query failed", sync_execute,
    )
    assert result["success"] is True
    assert sync_calls == ["SELECT 1"]


async def test_healer_agent_async_callable_object_stays_on_event_loop(monkeypatch):
    async def completion(*_args, **_kwargs):
        return '{"sql_query": "SELECT 1"}'

    monkeypatch.setattr(healer_agent, "run_completion", completion)
    loop_thread = threading.get_ident()
    observed_threads = []

    class AsyncExecutor:
        async def __call__(self, sql):
            observed_threads.append(threading.get_ident())
            assert sql == "SELECT 1"
            return QueryRows([{"ok": 1}])

    result = await healer_agent.HealerAgent(max_healing_attempts=1).heal_and_execute(
        "SELECT broken", "query failed", AsyncExecutor(),
    )
    assert result["success"] is True
    assert observed_threads == [loop_thread]


async def test_healer_agent_redacts_private_driver_error_and_propagates_cancel(monkeypatch):
    async def completion(*_args, **_kwargs):
        return '{"sql_query": "SELECT 1"}'

    monkeypatch.setattr(healer_agent, "run_completion", completion)

    def broken(_sql):
        raise RuntimeError(
            "postgresql://user:password@db.example/sales password=raw-secret",
        )

    failed = await healer_agent.HealerAgent(max_healing_attempts=1).heal_and_execute(
        "SELECT broken", "driver url=postgresql://u:p@db/x", broken,
    )
    assert failed["success"] is False
    assert "db.example" not in failed["final_error"]
    assert "raw-secret" not in failed["final_error"]
    assert "[redacted-url]" in failed["final_error"]

    class CancelExecutor:
        async def __call__(self, _sql):
            raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await healer_agent.HealerAgent(max_healing_attempts=1).heal_and_execute(
            "SELECT broken", "query failed", CancelExecutor(),
        )


async def test_execution_cancellation_propagates():
    class CancelRunner:
        async def execute(self, *_args, **_kwargs):
            raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await SqlExecutionAndHealingStage(CancelRunner()).run(context(), make_state())


async def test_stage_results_keep_standard_contract_for_invalid_input():
    result = await SqlExecutionAndHealingStage().run(context(), object())
    assert isinstance(result, StageResult)
    assert result.status == "failed"
    assert result.error.code == "invalid_stage_input"
