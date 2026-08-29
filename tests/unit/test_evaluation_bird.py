"""BIRD conversion and MySQL profile tests without external services."""

from collections import Counter

import pytest

from api.evaluation.bird import (
    bird_case,
    select_database_smoke,
    select_difficulty_stratified,
)


def _payload(question_id: int, db_id: str, *, sql: str = "SELECT 1", difficulty: str = "simple"):
    return {
        "question_id": question_id,
        "db_id": db_id,
        "question": f"question {question_id}",
        "evidence": "external knowledge",
        "SQL": sql,
        "difficulty": difficulty,
    }


def test_bird_case_maps_evidence_difficulty_and_order_semantics():
    case = bird_case(
        _payload(7, "fixture", sql="SELECT value FROM items ORDER BY value", difficulty="moderate"),
    )
    assert case.id == "bird-mini-dev-mysql-7"
    assert case.instructions == "external knowledge"
    assert case.difficulty == "medium"
    assert case.expected_outcome.order_sensitive is True
    assert case.graph_id == "fixture"


def test_bird_case_can_generate_no_evidence_track():
    case = bird_case(_payload(8, "fixture"), include_evidence=False)
    assert case.instructions is None
    assert "no-evidence" in case.tags


def test_smoke_selection_is_stable_and_covers_each_database_once():
    cases = [
        bird_case(_payload(1, "alpha")),
        bird_case(_payload(2, "alpha")),
        bird_case(_payload(3, "beta")),
    ]
    smoke = select_database_smoke(cases)
    assert [case.id for case in smoke] == ["bird-mini-dev-mysql-1", "bird-mini-dev-mysql-3"]
    assert all("smoke-11" in case.tags for case in smoke)


def test_stratified_selection_uses_proportional_largest_remainder_quotas():
    source = [
        bird_case(_payload(index, f"db-{index % 2}", difficulty=difficulty))
        for index, difficulty in enumerate(
            ["simple"] * 3 + ["moderate"] * 5 + ["challenging"] * 2,
            start=1,
        )
    ]

    selected = select_difficulty_stratified(source, sample_size=5, seed=7)

    assert Counter(case.difficulty for case in selected) == {
        "easy": 2,
        "medium": 2,
        "hard": 1,
    }
    assert len({case.id for case in selected}) == 5
    assert {case.database_id for case in selected} == {"db-0", "db-1"}
    assert all("difficulty-stratified" in case.tags for case in selected)
    assert all(case.metadata["sample_seed"] == 7 for case in selected)


def test_stratified_selection_is_reproducible_and_covers_databases():
    source = [
        bird_case(_payload(question_id, database, difficulty=difficulty))
        for question_id, (database, difficulty) in enumerate(
            (
                (database, difficulty)
                for database in ("alpha", "beta", "gamma", "delta")
                for difficulty in ("simple", "moderate", "challenging")
                for _repeat in range(3)
            ),
            start=1,
        )
    ]

    first = select_difficulty_stratified(source, sample_size=12, seed=42)
    repeated = select_difficulty_stratified(source, sample_size=12, seed=42)
    different = select_difficulty_stratified(source, sample_size=12, seed=43)

    assert [case.id for case in first] == [case.id for case in repeated]
    assert [case.id for case in first] != [case.id for case in different]
    assert {case.database_id for case in first} == {"alpha", "beta", "gamma", "delta"}


def test_stratified_selection_keeps_required_baseline_cases():
    source = [
        bird_case(_payload(index, f"db-{index % 3}", difficulty=difficulty))
        for index, difficulty in enumerate(
            ["simple"] * 6 + ["moderate"] * 10 + ["challenging"] * 4,
            start=1,
        )
    ]
    required_ids = [source[0].id, source[7].id, source[17].id]

    selected = select_difficulty_stratified(
        source,
        sample_size=10,
        seed=42,
        required_case_ids=required_ids,
    )

    assert set(required_ids).issubset(case.id for case in selected)
    required = [case for case in selected if case.id in required_ids]
    assert all(case.metadata["required_baseline_case"] is True for case in required)
    assert Counter(case.difficulty for case in selected) == {
        "easy": 3,
        "medium": 5,
        "hard": 2,
    }


def test_stratified_selection_rejects_invalid_sample_size():
    source = [bird_case(_payload(1, "alpha"))]

    with pytest.raises(ValueError, match="greater than zero"):
        select_difficulty_stratified(source, sample_size=0)
    with pytest.raises(ValueError, match="exceeds available"):
        select_difficulty_stratified(source, sample_size=2)
