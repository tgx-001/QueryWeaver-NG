"""BIRD Mini-Dev adapters for QueryWeaver's offline evaluator.

The converter keeps BIRD's external evidence as per-case instructions (the
official oracle-knowledge setting) and emits deterministic JSONL.  The SQL
runner uses a dedicated MySQL read-only account and positional result columns,
so equivalent SQL is not penalized merely for choosing different aliases.
"""

from __future__ import annotations

import asyncio
import json
import random
import re
import time
from collections import Counter
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

import pymysql

from .models import SqlExecutionArtifact, SqlTestCase
from .normalize import artifact_from_rows


DIFFICULTY_MAP = {
    "simple": "easy",
    "moderate": "medium",
    "challenging": "hard",
}
DIFFICULTY_ORDER = ("easy", "medium", "hard")


def _order_sensitive(sql: str) -> bool:
    """Mirror the usual BIRD/Spider rule: ORDER BY makes row order material."""

    return bool(re.search(r"\border\s+by\b", sql or "", flags=re.IGNORECASE))


def bird_case(payload: Mapping[str, Any], *, include_evidence: bool = True) -> SqlTestCase:
    """Convert one BIRD MySQL object to the local evaluation contract."""

    question_id = str(payload["question_id"])
    database_id = str(payload["db_id"]).strip()
    source_difficulty = str(payload.get("difficulty") or "").strip().lower()
    difficulty = DIFFICULTY_MAP.get(source_difficulty)
    if difficulty is None:
        raise ValueError(f"unsupported BIRD difficulty {source_difficulty!r} for question {question_id}")
    evidence = str(payload.get("evidence") or "").strip()
    ground_truth_sql = str(payload["SQL"]).strip()
    track = "oracle-evidence" if include_evidence else "no-evidence"
    return SqlTestCase(
        id=f"bird-mini-dev-mysql-{question_id}",
        database_id=database_id,
        graph_id=database_id,
        dialect="mysql",
        question=str(payload["question"]).strip(),
        instructions=evidence if include_evidence and evidence else None,
        ground_truth_sql=ground_truth_sql,
        expected_outcome={
            "kind": "sql",
            "order_sensitive": _order_sensitive(ground_truth_sql),
            # The SQL runner supplies stable positional names.  This preserves
            # SELECT-list position while ignoring aliases chosen by the model.
            "column_order_sensitive": True,
            "numeric_tolerance": 1e-6,
        },
        tags=["bird", "mini-dev", "mysql", track, database_id],
        difficulty=difficulty,
        metadata={
            "bird_question_id": int(payload["question_id"]),
            "bird_db_id": database_id,
            "source_difficulty": source_difficulty,
            "knowledge_track": track,
        },
    )


def load_bird_cases(source: str | Path, *, include_evidence: bool = True) -> list[SqlTestCase]:
    """Load and validate a BIRD MySQL JSON array in source order."""

    source_path = Path(source)
    payload = json.loads(source_path.read_text(encoding="utf-8"))
    if not isinstance(payload, list):
        raise ValueError("BIRD input must be a JSON array")
    cases = [bird_case(item, include_evidence=include_evidence) for item in payload]
    case_ids = [case.id for case in cases]
    if len(case_ids) != len(set(case_ids)):
        raise ValueError("BIRD input contains duplicate question_id values")
    return cases


def select_database_smoke(cases: Iterable[SqlTestCase]) -> list[SqlTestCase]:
    """Select the first source-ordered case from every database."""

    selected: list[SqlTestCase] = []
    seen: set[str] = set()
    for case in cases:
        if case.database_id in seen:
            continue
        selected.append(case.model_copy(update={"tags": [*case.tags, "smoke-11"]}))
        seen.add(case.database_id)
    return selected


def _difficulty_quotas(
    cases: list[SqlTestCase], sample_size: int,
) -> dict[str, int]:
    """Allocate proportional strata with deterministic largest remainders."""

    if sample_size <= 0:
        raise ValueError("sample_size must be greater than zero")
    if sample_size > len(cases):
        raise ValueError(
            f"sample_size {sample_size} exceeds available cases {len(cases)}"
        )
    counts = Counter(case.difficulty for case in cases)
    unsupported = sorted(str(value) for value in counts if value not in DIFFICULTY_ORDER)
    if unsupported:
        raise ValueError(f"unsupported normalized difficulty values: {unsupported}")

    total = len(cases)
    exact = {
        difficulty: sample_size * counts[difficulty] / total
        for difficulty in DIFFICULTY_ORDER
        if counts[difficulty]
    }
    quotas = {difficulty: int(value) for difficulty, value in exact.items()}
    remaining = sample_size - sum(quotas.values())
    priority = {difficulty: index for index, difficulty in enumerate(DIFFICULTY_ORDER)}
    ranked = sorted(
        exact,
        key=lambda difficulty: (
            -(exact[difficulty] - quotas[difficulty]),
            priority[difficulty],
        ),
    )
    for difficulty in ranked[:remaining]:
        quotas[difficulty] += 1
    return quotas


def _ensure_database_coverage(
    selected: list[SqlTestCase],
    cases: list[SqlTestCase],
    randomizer: random.Random,
    *,
    protected_ids: set[str] | None = None,
) -> list[SqlTestCase]:
    """Swap within difficulty strata until every source database is represented."""

    all_databases = sorted({case.database_id for case in cases})
    if len(selected) < len(all_databases):
        raise ValueError(
            "sample_size must be at least the database count when database coverage is enabled"
        )

    protected_ids = protected_ids or set()
    selected_ids = {case.id for case in selected}
    database_counts = Counter(case.database_id for case in selected)
    missing = [database for database in all_databases if not database_counts[database]]
    for database in missing:
        replacements = [
            case for case in cases
            if case.database_id == database and case.id not in selected_ids
        ]
        randomizer.shuffle(replacements)
        swapped = False
        for replacement in replacements:
            victims = [
                case for case in selected
                if case.difficulty == replacement.difficulty
                and database_counts[case.database_id] > 1
                and case.id not in protected_ids
            ]
            if not victims:
                continue
            victim = randomizer.choice(victims)
            selected[selected.index(victim)] = replacement
            selected_ids.remove(victim.id)
            selected_ids.add(replacement.id)
            database_counts[victim.database_id] -= 1
            database_counts[replacement.database_id] += 1
            swapped = True
            break
        if not swapped:
            raise ValueError(
                f"cannot preserve difficulty quotas while covering database {database!r}"
            )
    return selected


# pylint: disable-next=too-many-locals
def select_difficulty_stratified(
    cases: Iterable[SqlTestCase],
    *,
    sample_size: int = 50,
    seed: int = 42,
    ensure_database_coverage: bool = True,
    required_case_ids: Iterable[str] = (),
) -> list[SqlTestCase]:
    """Select a reproducible proportional sample stratified by BIRD difficulty.

    Sampling is performed without replacement.  When requested, database
    coverage is repaired only by swaps inside the same difficulty stratum, so
    the proportional quotas remain unchanged.  The final list is shuffled to
    avoid correlating execution time/provider conditions with difficulty.
    """

    source_cases = list(cases)
    quotas = _difficulty_quotas(source_cases, sample_size)
    by_id = {case.id: case for case in source_cases}
    required_ids = list(dict.fromkeys(required_case_ids))
    unknown_ids = [case_id for case_id in required_ids if case_id not in by_id]
    if unknown_ids:
        raise ValueError(f"required case IDs are not present in the source: {unknown_ids}")
    required = [by_id[case_id] for case_id in required_ids]
    required_counts = Counter(case.difficulty for case in required)
    over_quota = {
        difficulty: count
        for difficulty, count in required_counts.items()
        if count > quotas.get(difficulty, 0)
    }
    if over_quota:
        raise ValueError(
            f"required cases exceed one or more difficulty quotas: {over_quota}"
        )

    randomizer = random.Random(seed)
    selected: list[SqlTestCase] = list(required)
    required_id_set = set(required_ids)
    for difficulty in DIFFICULTY_ORDER:
        stratum = [
            case for case in source_cases
            if case.difficulty == difficulty and case.id not in required_id_set
        ]
        remaining_quota = quotas.get(difficulty, 0) - required_counts[difficulty]
        selected.extend(randomizer.sample(stratum, remaining_quota))
    if ensure_database_coverage:
        selected = _ensure_database_coverage(
            selected,
            source_cases,
            randomizer,
            protected_ids=required_id_set,
        )
    randomizer.shuffle(selected)

    sample_tag = f"stratified-{sample_size}"
    seed_tag = f"sample-seed-{seed}"
    return [
        case.model_copy(update={
            "tags": [*case.tags, "difficulty-stratified", sample_tag, seed_tag],
            "metadata": {
                **case.metadata,
                "sample_method": "difficulty-proportional-largest-remainder",
                "sample_size": sample_size,
                "sample_seed": seed,
                "database_coverage": ensure_database_coverage,
                "required_baseline_case": case.id in required_id_set,
            },
        })
        for case in selected
    ]


def write_bird_jsonl(
    cases: Iterable[SqlTestCase],
    destination: str | Path,
    *,
    name: str,
    description: str,
) -> Path:
    """Write deterministic BIRD evaluation JSONL to an explicit path."""

    output = Path(destination)
    output.parent.mkdir(parents=True, exist_ok=True)
    metadata = {
        "_dataset": {
            "name": name,
            "version": "bird-mini-dev-mysql-2025-07-03",
            "owner": "BIRD / local QueryWeaver evaluation",
            "source": "local birdsql/bird_mini_dev MySQL conversion",
            "description": description,
        }
    }
    lines = [json.dumps(metadata, ensure_ascii=False, sort_keys=True)]
    lines.extend(
        json.dumps(case.model_dump(mode="json", exclude_none=True), ensure_ascii=False, sort_keys=True)
        for case in cases
    )
    output.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return output


class BirdMySqlRunner:
    """Execute one BIRD SQL statement through a dedicated read-only account."""

    def __init__(  # pylint: disable=too-many-arguments
        self,
        *,
        host: str = "127.0.0.1",
        port: int = 3307,
        user: str = "bird_eval",
        password: str,
        connect_timeout: int = 10,
        execution_timeout_ms: int = 60_000,
    ) -> None:
        if not password:
            raise ValueError("BIRD MySQL password is required")
        self.host = host
        self.port = int(port)
        self.user = user
        self.password = password
        self.connect_timeout = int(connect_timeout)
        self.execution_timeout_ms = int(execution_timeout_ms)

    async def __call__(self, case: SqlTestCase, sql: str) -> SqlExecutionArtifact:
        return await asyncio.to_thread(self._execute, case, sql)

    def _execute(self, case: SqlTestCase, sql: str) -> SqlExecutionArtifact:
        started = time.perf_counter()
        connection = pymysql.connect(
            host=self.host,
            port=self.port,
            user=self.user,
            password=self.password,
            database=case.database_id,
            charset="utf8mb4",
            autocommit=False,
            connect_timeout=self.connect_timeout,
            read_timeout=max(1, self.execution_timeout_ms // 1000 + 5),
            write_timeout=self.connect_timeout,
            cursorclass=pymysql.cursors.SSCursor,
        )
        try:
            with connection.cursor() as cursor:
                cursor.execute("SET SESSION TRANSACTION READ ONLY")
                cursor.execute(f"SET SESSION MAX_EXECUTION_TIME = {self.execution_timeout_ms}")
                cursor.execute(sql)
                width = len(cursor.description or ())
                artifact = artifact_from_rows(
                    sql,
                    cursor,
                    database_id=case.database_id,
                    dialect=case.dialect,
                    columns=[f"column_{index}" for index in range(width)],
                )
            connection.rollback()
        finally:
            connection.close()
        elapsed_ms = (time.perf_counter() - started) * 1000
        artifact.execution_time_ms = elapsed_ms
        return artifact


__all__ = [
    "BirdMySqlRunner",
    "bird_case",
    "load_bird_cases",
    "select_difficulty_stratified",
    "select_database_smoke",
    "write_bird_jsonl",
]
