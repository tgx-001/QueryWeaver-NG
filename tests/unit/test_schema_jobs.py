"""Unit tests for schema synchronization reliability primitives."""

import asyncio
from dataclasses import FrozenInstanceError
from datetime import datetime, timezone
import threading

import pytest

from api.capabilities import ExtractedSchema
from api.schema_jobs import (
    FailureClassifier,
    InMemorySchemaSyncJobStore,
    SchemaJobStoreError,
    SchemaSyncCoordinator,
    SchemaSyncCoordinatorError,
    SchemaSyncJob,
)


def make_schema(table="orders", description="description", sample="1"):
    return ExtractedSchema.from_parts(
        "sales",
        {table: {
            "description": description,
            "columns": {"id": {"type": "integer", "sample_values": [sample]}},
        }},
        {},
    )


class QueueExtractor:
    def __init__(self, *results):
        self.results = list(results)
        self.calls = 0

    async def extract(self):
        self.calls += 1
        result = self.results.pop(0)
        if isinstance(result, BaseException):
            raise result
        return result


class PerJobExtractor:
    def __init__(self, results):
        self.results = {key: list(value) for key, value in results.items()}

    async def extract(self, job):
        result = self.results[job.job_id].pop(0)
        if isinstance(result, BaseException):
            raise result
        return result


@pytest.fixture
def pending_job():
    return SchemaSyncJob(
        job_id="job-1",
        graph_id="graph-a",
        mode="initial",
        started_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )


def test_job_is_immutable_and_safe_without_payload_or_url():
    job = SchemaSyncJob(
        job_id="job-1",
        graph_id="graph-a",
        mode="refresh",
        error_code="password=raw",
        source_hash="hash-1",
        commit_phase="started",
    )

    assert "password=raw" not in repr(job)
    assert "postgresql://" not in repr(job)
    assert "prepared" not in job.to_dict()
    with pytest.raises(FrozenInstanceError):
        job.status = "completed"


async def test_job_store_is_graph_scoped_and_rejects_duplicate_or_invalid_transitions(pending_job):
    store = InMemorySchemaSyncJobStore()
    await store.create(pending_job)
    with pytest.raises(SchemaJobStoreError) as duplicate:
        await store.create(pending_job)
    assert duplicate.value.code == "job_exists"
    with pytest.raises(SchemaJobStoreError) as hidden:
        await store.get("job-1", "graph-b")
    assert hidden.value.code == "job_not_found"

    extracting = await store.update("job-1", "graph-a", status="extracting")
    assert extracting.status == "extracting"
    with pytest.raises(SchemaJobStoreError) as invalid:
        await store.update("job-1", "graph-a", status="pending")
    assert invalid.value.code == "invalid_status_transition"
    assert [job.job_id for job in await store.list("graph-a")] == ["job-1"]
    assert await store.list("graph-b") == []


async def test_store_allows_controlled_prepare_retry_transition(pending_job):
    """A transient prepare failure restarts extraction through a valid state edge."""

    store = InMemorySchemaSyncJobStore()
    await store.create(pending_job)
    await store.update(pending_job.job_id, pending_job.graph_id, status="extracting")
    await store.update(pending_job.job_id, pending_job.graph_id, status="preparing")
    retry = await store.update(
        pending_job.job_id, pending_job.graph_id, status="extracting",
        retry_count=1, error_code="temporary_unavailable", failure_category="transient",
    )
    assert retry.status == "extracting"
    assert retry.retry_count == 1


def test_failure_classifier_uses_codes_and_types_not_public_messages():
    classifier = FailureClassifier()
    assert classifier.classify(RuntimeError("rate limit transient")) == "permanent_data"
    assert classifier.classify(RuntimeError("hidden"), code="rate_limited") == "transient"
    assert classifier.classify(PermissionError("hidden")) == "source_auth"
    assert classifier.classify(ValueError("hidden")) == "invalid_config"
    assert classifier.classify(RuntimeError("hidden"), retryable=True) == "transient"
    assert classifier.classify(RuntimeError("hidden"), code="partial_commit") == "partial_commit"


async def test_coordinator_success_flow_and_prepare_failure_never_commits():
    store = InMemorySchemaSyncJobStore()
    extractor = QueueExtractor(make_schema())
    prepared = []
    committed = []

    async def prepare(schema):
        prepared.append(schema.source_hash)
        return {"prepared": schema.source_hash}

    async def commit(payload):
        committed.append(payload)

    coordinator = SchemaSyncCoordinator(
        extractor, prepare, commit, store=store,
    )
    job = await coordinator.create_job("graph-a", mode="initial", job_id="success")
    completed = await coordinator.run(job.job_id, "graph-a")
    assert completed.status == "completed"
    assert completed.total_tables == 1
    assert completed.processed_tables == 1
    assert prepared and committed == [{"prepared": make_schema().source_hash}]

    failing_store = InMemorySchemaSyncJobStore()
    failing_extractor = QueueExtractor(make_schema())
    calls = []

    async def failing_prepare(_schema):
        raise ValueError("invalid preparation")

    async def never_commit(_payload):
        calls.append(True)

    failing_coordinator = SchemaSyncCoordinator(
        failing_extractor, failing_prepare, never_commit, store=failing_store,
    )
    failing_job = await failing_coordinator.create_job("graph-a", job_id="prepare-fail")
    failed = await failing_coordinator.run(failing_job.job_id, "graph-a")
    assert failed.status == "failed"
    assert failed.failure_category == "invalid_config"
    assert calls == []


async def test_consistency_is_post_commit_and_failed_check_is_resumable():
    store = InMemorySchemaSyncJobStore()
    source = make_schema()
    extractor = QueueExtractor(source, source)
    events = []
    check_results = iter((False, True))

    async def prepare(schema):
        events.append("prepare")
        return schema

    async def commit(_payload):
        events.append("commit")

    async def consistency(_job, _schema, _prepared):
        events.append("consistency")
        return next(check_results)

    coordinator = SchemaSyncCoordinator(
        extractor, prepare, commit, store=store,
        consistency_checker=consistency,
    )
    job = await coordinator.create_job("graph-a", job_id="post-commit-check")
    failed = await coordinator.run(job.job_id, job.graph_id)
    assert events == ["prepare", "commit", "consistency"]
    assert failed.status == "failed"
    assert failed.error_code == "commit_inconsistent"
    assert failed.failure_category == "partial_commit"
    assert failed.resumable is True

    resumed = await coordinator.resume(job.job_id, job.graph_id)
    assert resumed.status == "completed"
    assert events == [
        "prepare", "commit", "consistency", "commit", "consistency",
    ]


async def test_transient_retry_uses_exponential_delay_and_permanent_error_stops():
    store = InMemorySchemaSyncJobStore()
    extractor = QueueExtractor(ConnectionError("temporary"), make_schema())
    delays = []

    async def prepare(schema):
        return schema

    async def commit(_payload):
        return None

    async def sleep(delay):
        delays.append(delay)

    coordinator = SchemaSyncCoordinator(
        extractor, prepare, commit, store=store, max_retries=2,
        base_delay_seconds=0.25, jitter_fn=lambda attempt: attempt * 0.01,
        sleep_fn=sleep,
    )
    job = await coordinator.create_job("graph-a", job_id="retry")
    completed = await coordinator.run(job.job_id, "graph-a")
    assert completed.status == "completed"
    assert completed.retry_count == 1
    assert delays == [pytest.approx(0.26)]

    permanent_store = InMemorySchemaSyncJobStore()
    permanent_extractor = QueueExtractor(PermissionError("temporary-looking"), make_schema())
    permanent_coordinator = SchemaSyncCoordinator(
        permanent_extractor, prepare, commit, store=permanent_store,
        max_retries=3, sleep_fn=sleep,
    )
    permanent_job = await permanent_coordinator.create_job("graph-a", job_id="auth")
    failed = await permanent_coordinator.run(permanent_job.job_id, "graph-a")
    assert failed.status == "failed"
    assert failed.failure_category == "source_auth"
    assert permanent_extractor.calls == 1


async def test_transient_prepare_failure_restarts_from_extracting():
    store = InMemorySchemaSyncJobStore()
    extractor = QueueExtractor(make_schema(), make_schema())
    prepare_calls = []

    async def prepare(schema):
        prepare_calls.append(schema.source_hash)
        if len(prepare_calls) == 1:
            raise ConnectionError("temporary preparation backend")
        return schema

    async def commit(_payload):
        return None

    coordinator = SchemaSyncCoordinator(
        extractor, prepare, commit, store=store, max_retries=1,
    )
    job = await coordinator.create_job("graph-a", job_id="prepare-retry")
    completed = await coordinator.run(job.job_id, "graph-a")
    assert completed.status == "completed"
    assert completed.retry_count == 1
    assert extractor.calls == 2


async def test_parameter_mapping_is_exact_and_sync_stages_are_offloaded():
    store = InMemorySchemaSyncJobStore()
    extractor = QueueExtractor(make_schema())
    main_thread = threading.get_ident()
    calls = {}

    def prepare(job_id, graph_id):
        calls["prepare"] = (job_id, graph_id, threading.get_ident())
        return {"job_id": job_id, "graph_id": graph_id}

    def check(job_id, graph_id, prepared):
        calls["check"] = (job_id, graph_id, prepared, threading.get_ident())
        return True

    def commit(payload, job_id, graph_id):
        calls["commit"] = (payload, job_id, graph_id, threading.get_ident())

    coordinator = SchemaSyncCoordinator(
        extractor, prepare, commit, store=store, consistency_checker=check,
    )
    job = await coordinator.create_job("graph-a", job_id="exact-ids")
    completed = await coordinator.run(job.job_id, job.graph_id)

    assert completed.status == "completed"
    assert calls["prepare"][:2] == ("exact-ids", "graph-a")
    assert calls["check"][:3] == (
        "exact-ids", "graph-a", {"job_id": "exact-ids", "graph_id": "graph-a"},
    )
    assert calls["commit"][:3] == (
        {"job_id": "exact-ids", "graph_id": "graph-a"}, "exact-ids", "graph-a",
    )
    assert calls["prepare"][2] != main_thread
    assert calls["check"][3] != main_thread
    assert calls["commit"][3] != main_thread


async def test_commit_failure_is_partial_and_resume_requires_same_source_hash():
    store = InMemorySchemaSyncJobStore()
    source = make_schema()
    extractor = QueueExtractor(source, source)
    commit_calls = []

    async def prepare(schema):
        return {"source_hash": schema.source_hash}

    async def commit(payload):
        commit_calls.append(payload)
        if len(commit_calls) == 1:
            raise RuntimeError("backend failed")

    coordinator = SchemaSyncCoordinator(extractor, prepare, commit, store=store)
    job = await coordinator.create_job("graph-a", job_id="partial")
    failed = await coordinator.run(job.job_id, "graph-a")
    assert failed.status == "failed"
    assert failed.failure_category == "partial_commit"
    assert failed.resumable is True
    resumed = await coordinator.resume(job.job_id)
    assert resumed.status == "completed"
    assert len(commit_calls) == 2

    mismatch_store = InMemorySchemaSyncJobStore()
    mismatch_extractor = QueueExtractor(source, make_schema(table="customers"))
    mismatch_calls = []

    async def mismatch_commit(_payload):
        mismatch_calls.append(True)
        raise RuntimeError("first commit failure")

    mismatch_coordinator = SchemaSyncCoordinator(
        mismatch_extractor, prepare, mismatch_commit, store=mismatch_store,
    )
    mismatch_job = await mismatch_coordinator.create_job("graph-a", job_id="mismatch")
    mismatch_failed = await mismatch_coordinator.run(mismatch_job.job_id, "graph-a")
    assert mismatch_failed.resumable is True
    with pytest.raises(SchemaSyncCoordinatorError) as changed:
        await mismatch_coordinator.resume(mismatch_job.job_id, "graph-a")
    assert changed.value.code == "source_hash_changed"
    final = await mismatch_store.get(mismatch_job.job_id, "graph-a")
    assert final.failure_category == "source_schema"
    assert mismatch_calls == [True]


async def test_resume_transient_reextract_keeps_resumable_payload():
    store = InMemorySchemaSyncJobStore()
    source = make_schema()
    extractor = QueueExtractor(source, ConnectionError("temporary source outage"))
    commit_calls = []

    async def prepare(schema):
        return {"source_hash": schema.source_hash}

    async def commit(payload):
        commit_calls.append(payload)
        if len(commit_calls) == 1:
            raise RuntimeError("commit backend failed")

    coordinator = SchemaSyncCoordinator(extractor, prepare, commit, store=store)
    job = await coordinator.create_job("graph-a", job_id="resume-transient")
    failed = await coordinator.run(job.job_id, job.graph_id)
    assert failed.resumable is True

    with pytest.raises(SchemaSyncCoordinatorError) as retry_error:
        await coordinator.resume(job.job_id, job.graph_id)
    assert retry_error.value.retryable is True
    after = await store.get(job.job_id, job.graph_id)
    assert after.status == "failed"
    assert after.failure_category == "transient"
    assert after.resumable is True
    assert await coordinator.prepared_payload_store.get(job.job_id) is not None


def test_coordinator_and_store_errors_redact_code_message_and_serialization():
    coordinator_error = SchemaSyncCoordinatorError(
        "postgresql://user:password@db.example/sales",
        False,
        "dsn=postgresql://user:password@db.example/sales password=raw-secret",
    )
    store_error = SchemaJobStoreError(
        "api_key=raw-key",
        "mysql://user:password@db.example/sales credential=raw-secret",
    )
    for rendered in (
        repr(coordinator_error), str(coordinator_error), repr(store_error), str(store_error),
        str(coordinator_error.to_dict()), str(store_error.to_dict()),
    ):
        assert "raw-secret" not in rendered
        assert "raw-key" not in rendered
        assert "postgresql://" not in rendered
        assert "mysql://" not in rendered
    assert coordinator_error.code == "[redacted-url]"
    assert store_error.code == "api_key=[redacted]"


async def test_resume_second_commit_failure_remains_partial_and_concurrent_jobs_are_isolated():
    store = InMemorySchemaSyncJobStore()
    source_a = make_schema("a")
    source_b = make_schema("b")
    extractor = PerJobExtractor({"a": [source_a, source_a], "b": [source_b, source_b]})
    commits = []

    async def prepare(schema):
        return schema.source_hash

    async def commit(payload):
        commits.append(payload)
        if len(commits) in (1, 2, 3):
            raise RuntimeError("partial")

    coordinator = SchemaSyncCoordinator(extractor, prepare, commit, store=store)
    job_a = await coordinator.create_job("graph-a", job_id="a")
    job_b = await coordinator.create_job("graph-b", job_id="b")
    first_a, first_b = await asyncio.gather(
        coordinator.run(job_a.job_id, job_a.graph_id),
        coordinator.run(job_b.job_id, job_b.graph_id),
    )
    assert first_a.failure_category == "partial_commit"
    assert first_b.failure_category == "partial_commit"
    with pytest.raises(SchemaSyncCoordinatorError) as second:
        await coordinator.resume(job_a.job_id, job_a.graph_id)
    assert second.value.code == "operation_failed"
    final = await store.get(job_a.job_id, job_a.graph_id)
    assert final.failure_category == "partial_commit"
    assert final.resumable is True


async def test_cancellation_marks_job_and_propagates_with_commit_partial_state():
    store = InMemorySchemaSyncJobStore()
    extractor = QueueExtractor(make_schema())
    commit_started = asyncio.Event()
    release_commit = asyncio.Event()

    async def prepare(schema):
        return schema

    async def commit(_payload):
        commit_started.set()
        await release_commit.wait()

    coordinator = SchemaSyncCoordinator(extractor, prepare, commit, store=store)
    job = await coordinator.create_job("graph-a", job_id="cancel")
    task = asyncio.create_task(coordinator.run(job.job_id, "graph-a"))
    await commit_started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    cancelled = await store.get(job.job_id, "graph-a")
    assert cancelled.status == "failed"
    assert cancelled.error_code == "operation_cancelled"
    assert cancelled.failure_category == "partial_commit"
    assert cancelled.resumable is True
    release_commit.set()


async def test_cancellation_during_retry_backoff_is_recorded_and_propagated():
    store = InMemorySchemaSyncJobStore()
    extractor = QueueExtractor(ConnectionError("temporary"), make_schema())
    backoff_started = asyncio.Event()
    release_backoff = asyncio.Event()

    async def prepare(schema):
        return schema

    async def commit(_payload):
        return None

    async def sleep(_delay):
        backoff_started.set()
        await release_backoff.wait()

    coordinator = SchemaSyncCoordinator(
        extractor, prepare, commit, store=store, max_retries=1,
        base_delay_seconds=1, sleep_fn=sleep,
    )
    job = await coordinator.create_job("graph-a", job_id="cancel-backoff")
    task = asyncio.create_task(coordinator.run(job.job_id, "graph-a"))
    await backoff_started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    cancelled = await store.get(job.job_id, "graph-a")
    assert cancelled.status == "failed"
    assert cancelled.error_code == "operation_cancelled"
    assert cancelled.resumable is False
    release_backoff.set()
