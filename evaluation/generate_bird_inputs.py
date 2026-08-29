"""Generate QueryWeaver JSONL inputs from local BIRD Mini-Dev MySQL data."""

from __future__ import annotations

import argparse
from collections import Counter
from pathlib import Path

from api.evaluation.bird import (
    load_bird_cases,
    select_database_smoke,
    select_difficulty_stratified,
    write_bird_jsonl,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, help="Path to mini_dev_mysql.json")
    parser.add_argument(
        "--output-dir", default="evaluation/datasets", help="Destination directory for JSONL files",
    )
    parser.add_argument(
        "--no-evidence", action="store_true", help="Omit BIRD external knowledge from instructions",
    )
    parser.add_argument(
        "--stratified-size", type=int, default=50,
        help="Difficulty-stratified sample size (default: 50)",
    )
    parser.add_argument(
        "--seed", type=int, default=42,
        help="Random seed for reproducible stratified sampling (default: 42)",
    )
    parser.add_argument(
        "--no-database-coverage", action="store_true",
        help="Do not force every database into the stratified sample",
    )
    return parser


def main() -> int:
    args = build_parser().parse_args()
    output_dir = Path(args.output_dir)
    include_evidence = not args.no_evidence
    track = "oracle-evidence" if include_evidence else "no-evidence"
    cases = load_bird_cases(args.source, include_evidence=include_evidence)
    smoke = select_database_smoke(cases)
    stratified = select_difficulty_stratified(
        cases,
        sample_size=args.stratified_size,
        seed=args.seed,
        ensure_database_coverage=not args.no_database_coverage,
        required_case_ids=(case.id for case in smoke),
    )
    full_path = write_bird_jsonl(
        cases,
        output_dir / f"bird_mini_dev_mysql_{track}.jsonl",
        name=f"bird-mini-dev-mysql-{track}",
        description=f"All BIRD Mini-Dev MySQL cases using the {track} track.",
    )
    smoke_path = write_bird_jsonl(
        smoke,
        output_dir / f"bird_mini_dev_mysql_{track}_smoke_11.jsonl",
        name=f"bird-mini-dev-mysql-{track}-smoke-11",
        description=f"Deterministic one-case-per-database smoke set using the {track} track.",
    )
    stratified_path = write_bird_jsonl(
        stratified,
        output_dir / f"bird_mini_dev_mysql_{track}_stratified_{args.stratified_size}.jsonl",
        name=f"bird-mini-dev-mysql-{track}-stratified-{args.stratified_size}",
        description=(
            f"Difficulty-proportional BIRD Mini-Dev MySQL sample using the {track} track; "
            f"seed={args.seed}; includes_smoke_11=True; "
            f"database_coverage={not args.no_database_coverage}."
        ),
    )
    counts = Counter(case.database_id for case in cases)
    print(f"full={full_path} cases={len(cases)} databases={len(counts)}")
    print(f"smoke={smoke_path} cases={len(smoke)} databases={len({c.database_id for c in smoke})}")
    difficulty_counts = Counter(case.difficulty for case in stratified)
    print(
        f"stratified={stratified_path} cases={len(stratified)} "
        f"databases={len({case.database_id for case in stratified})} seed={args.seed} "
        f"difficulty={dict(sorted(difficulty_counts.items()))}"
    )
    for case in smoke:
        print(f"{case.database_id}: {case.id} ({case.difficulty})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
