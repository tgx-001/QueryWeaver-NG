"""Run QueryWeaver against a generated BIRD MySQL evaluation JSONL file."""

from __future__ import annotations

import argparse
import asyncio
import os
from pathlib import Path
from urllib.parse import unquote, urlsplit

from api.config import Config
from api.core.text2sql import run_query
from api.evaluation import (
    EvaluationDatasetLoader,
    EvaluationRunner,
    OnlinePipelineInvoker,
    write_markdown_report,
    write_report,
)
from api.evaluation.bird import BirdMySqlRunner
from api.extensions import db
from api.graph import get_db_description


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", required=True)
    parser.add_argument("--report", required=True)
    parser.add_argument(
        "--markdown-report",
        help="optional Markdown path (default: the JSON report path with a .md suffix)",
    )
    parser.add_argument("--host", default=os.getenv("BIRD_MYSQL_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.getenv("BIRD_MYSQL_PORT", "3307")))
    parser.add_argument("--user", default=os.getenv("BIRD_MYSQL_USER", "bird_eval"))
    parser.add_argument("--max-concurrency", type=int, default=1)
    parser.add_argument(
        "--evaluation-mode",
        choices=["end_to_end", "sql_only"],
        default="end_to_end",
        help="score the complete pipeline (default) or generated SQL only",
    )
    parser.add_argument(
        "--credentials-from-graph",
        action="store_true",
        help="Reuse the first evaluation graph's stored MySQL endpoint and credentials",
    )
    return parser


async def _connection_settings(args: argparse.Namespace, dataset):
    password = os.getenv("BIRD_MYSQL_PASSWORD", "")
    if args.credentials_from_graph:
        if not dataset.cases:
            raise RuntimeError("cannot resolve credentials from an empty dataset")
        graph_id = f"evaluation_{dataset.cases[0].graph_id}"
        _description, database_url = await get_db_description(graph_id, db=db)
        parsed = urlsplit(database_url)
        if not parsed.hostname or not parsed.username or parsed.password is None:
            raise RuntimeError("evaluation graph does not contain a complete MySQL connection URL")
        return parsed.hostname, parsed.port or 3306, unquote(parsed.username), unquote(parsed.password)
    if not password:
        raise RuntimeError(
            "BIRD_MYSQL_PASSWORD must be set, or pass --credentials-from-graph"
        )
    return args.host, args.port, args.user, password


async def _preflight_gold(dataset, sql_runner: BirdMySqlRunner) -> None:
    """Prove all selected gold SQL can execute before spending model calls."""

    for case in dataset.cases:
        artifact = await sql_runner(case, case.ground_truth_sql or "")
        print(
            f"gold_preflight=ok case={case.id} database={case.database_id} "
            f"rows={artifact.row_count} elapsed_ms={artifact.execution_time_ms:.1f}"
        )


async def run(args: argparse.Namespace) -> int:
    dataset = EvaluationDatasetLoader().load(args.dataset, dialect="mysql")
    host, port, user, password = await _connection_settings(args, dataset)
    sql_runner = BirdMySqlRunner(
        host=host,
        port=port,
        user=user,
        password=password,
    )
    profile = "v2" if Config.PIPELINE_V2_ENABLED else "legacy"
    governance = (
        f"governance-{Config.SQL_GOVERNANCE_MODE}"
        if Config.SQL_GOVERNANCE_ENABLED else "governance-off"
    )
    label = (
        f"bird-mysql-{profile}-{governance}-{Config.LLM_MODEL}"
        f"-rel{Config.RELEVANCY_MAX_TOKENS}"
    )
    runner = EvaluationRunner(
        OnlinePipelineInvoker(
            run_query,
            db=db,
            user_id="evaluation",
            use_memory=False,
            use_user_rules=False,
        ),
        sql_runner,
        max_concurrency=args.max_concurrency,
        label=label,
        evaluation_mode=args.evaluation_mode,
    )
    try:
        await _preflight_gold(dataset, sql_runner)
        report = await runner.run(dataset)
        report.metadata.update({
            "pipeline_v2_enabled": Config.PIPELINE_V2_ENABLED,
            "sql_governance_enabled": Config.SQL_GOVERNANCE_ENABLED,
            "sql_governance_mode": Config.SQL_GOVERNANCE_MODE,
            "model": Config.LLM_MODEL,
            # Avoid a generic "token" key name: report sanitization treats it
            # as credential-like even though this value is only a size limit.
            "relevancy_output_limit": Config.RELEVANCY_MAX_TOKENS,
            "relevancy_timeout_seconds": Config.RELEVANCY_TIMEOUT_SECONDS,
            "memory_enabled": False,
            "user_rules_enabled": False,
            "knowledge_track": "oracle-evidence",
            "database_count": len({case.database_id for case in dataset.cases}),
            "evaluation_mode": args.evaluation_mode,
        })
        destination = write_report(report, Path(args.report))
        markdown_destination = write_markdown_report(
            report,
            Path(args.markdown_report) if args.markdown_report else destination.with_suffix(".md"),
            source_json=destination,
            dataset=dataset,
        )
        print(
            f"report={destination} markdown_report={markdown_destination} "
            f"total={report.total_cases} passed={report.passed_cases} "
            f"failed={report.failed_cases} errors={report.error_cases} "
            f"pass_rate={report.pass_rate:.4f} "
            f"text2sql_execution_accuracy={report.text2sql_execution_accuracy:.4f} "
            f"pipeline_end_to_end_success_rate="
            f"{report.pipeline_end_to_end_success_rate:.4f}"
        )
        return 0 if report.failed_cases == 0 and report.error_cases == 0 else 1
    finally:
        await db.neo4j.close()


def main() -> int:
    return asyncio.run(run(build_parser().parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())
