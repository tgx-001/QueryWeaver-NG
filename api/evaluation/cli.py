"""Minimal offline evaluation command line interface.

``run`` intentionally has no implicit database/model profile.  A real profile
resolver can be added by an application wrapper; the command exits clearly
when one is not supplied rather than connecting with ambient credentials.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .compare import compare_reports
from .dataset import EvaluationDatasetLoader
from .report import read_report, write_markdown_report, write_report
from .runner import EvaluationRunner


def _dataset_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("dataset", help="JSONL dataset path")
    parser.add_argument("--case-id", action="append", default=[], dest="case_ids")
    parser.add_argument("--tag", action="append", default=[])
    parser.add_argument("--dialect", choices=["postgresql", "mysql", "snowflake"])
    parser.add_argument("--reject-blank-lines", action="store_true")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m api.evaluation.cli")
    commands = parser.add_subparsers(dest="command", required=True)

    validate = commands.add_parser("validate", help="validate and filter a JSONL dataset")
    _dataset_args(validate)

    run = commands.add_parser("run", help="run or dry-run an evaluation dataset")
    _dataset_args(run)
    run.add_argument("--dry-run", action="store_true")
    run.add_argument("--output", required=True, help="explicit JSON report path")
    run.add_argument("--profile", help="application-provided profile name (not built in)")
    run.add_argument("--max-concurrency", type=int, default=4)
    run.add_argument(
        "--evaluation-mode",
        choices=["end_to_end", "sql_only"],
        default="end_to_end",
        help="score the complete pipeline (default) or generated SQL only",
    )

    compare = commands.add_parser("compare", help="compare baseline and candidate reports")
    compare.add_argument("baseline")
    compare.add_argument("candidate")
    compare.add_argument("--output", help="optional explicit comparison report path")
    compare.add_argument("--fail-on-regression", action="store_true")

    render = commands.add_parser(
        "render", help="render an existing JSON evaluation report as readable Markdown",
    )
    render.add_argument("report", help="existing evaluation JSON report path")
    render.add_argument(
        "--output",
        help="Markdown output path (default: replace the JSON suffix with .md)",
    )
    render.add_argument(
        "--dataset",
        help="optional source JSONL used for difficulty enrichment and Gold Schema coverage",
    )
    return parser


def _load_dataset(args: argparse.Namespace):
    loader = EvaluationDatasetLoader(reject_blank_lines=args.reject_blank_lines)
    return loader.load(
        args.dataset,
        case_ids=args.case_ids,
        tags=args.tag,
        dialect=args.dialect,
    )


def main(argv: list[str] | None = None) -> int:  # pylint: disable=too-many-return-statements
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "validate":
            dataset = _load_dataset(args)
            payload = {
                "source_path": dataset.source_path,
                # Pydantic's FieldInfo annotation is a pylint false positive.
                "metadata": dataset.metadata.model_dump(mode="json", exclude_none=True),  # pylint: disable=no-member
                "case_count": len(dataset.cases),
                "skipped_cases": dataset.skipped_cases,
                "case_ids": dataset.case_ids(),
            }
            # ASCII stdout is stable across Windows code pages; report files
            # remain UTF-8 via ``write_report``.
            print(json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(",", ":")))
            return 0
        if args.command == "run":
            dataset = _load_dataset(args)
            if not args.dry_run:
                print(
                    "No evaluation profile resolver is registered for CLI run; "
                    "use --dry-run or inject EvaluationRunner from Python.",
                    file=sys.stderr,
                )
                return 2
            report = EvaluationRunner(
                max_concurrency=args.max_concurrency,
                evaluation_mode=args.evaluation_mode,
            ).dry_run(dataset)
            write_report(report, args.output)
            return 0
        if args.command == "compare":
            baseline = read_report(args.baseline)
            candidate = read_report(args.candidate)
            comparison = compare_reports(
                baseline,
                candidate,
                fail_on_regression=args.fail_on_regression,
            )
            if args.output:
                write_report(comparison, args.output)
            else:
                print(json.dumps(
                    comparison.model_dump(mode="json", exclude_none=True),
                    ensure_ascii=True, sort_keys=True, separators=(",", ":"),
                ))
            return 1 if comparison.should_fail else 0
        if args.command == "render":
            report = read_report(args.report)
            dataset = None
            if args.dataset:
                dataset = EvaluationDatasetLoader().load(args.dataset)
                difficulty_by_id = {
                    case.id: case.difficulty for case in dataset.cases
                }
                for result in report.results:
                    if result.test_case_id in difficulty_by_id:
                        result.difficulty = difficulty_by_id[result.test_case_id]
                report.finalize()
            destination = Path(args.output) if args.output else Path(args.report).with_suffix(".md")
            write_markdown_report(
                report, destination, source_json=args.report, dataset=dataset,
            )
            print(str(destination))
            return 0
    except (OSError, ValueError, TypeError) as exc:
        print(f"evaluation error: {exc}", file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":  # pragma: no cover - exercised by Python module CLI
    raise SystemExit(main())


__all__ = ["build_parser", "main"]
