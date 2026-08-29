"""将成功查询的元数据写入 Neo4j，并把结果写为 CSV。"""

from __future__ import annotations

import asyncio
import csv
import hashlib
import json
import logging
import time
import uuid
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from api.config import Config
from api.core.db_resolver import resolve_stores


log = logging.getLogger(__name__)


def result_root() -> Path:
    """返回固定的结果目录绝对路径。"""
    return Path(Config.QUERY_RESULTS_PATH).expanduser().resolve()


def _json_value(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    return str(value)


def _csv_value(value: Any) -> str:
    """转为 CSV 文本，并阻断表格程序中的公式注入。"""
    text = "" if value is None else str(_json_value(value))
    if text.startswith(("=", "+", "-", "@")):
        return "'" + text
    return text


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = list(dict.fromkeys(key for row in rows for key in row))
    with path.open("w", encoding="utf-8-sig", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=fieldnames or ["result"])
        writer.writeheader()
        for row in rows:
            writer.writerow({key: _csv_value(row.get(key)) for key in fieldnames})


async def save_query_history(
    user_id: str,
    graph_id: str,
    question: str,
    result,
    *,
    db=None,
) -> dict[str, Any]:
    """持久化一次成功 SQL 查询，并返回历史记录。"""
    history_id = str(uuid.uuid4())
    rows = [dict(row) for row in (result.results or []) if isinstance(row, dict)]
    preview = [
        {key: _json_value(value) for key, value in row.items()}
        for row in rows[:Config.QUERY_HISTORY_PREVIEW_ROWS]
    ]
    user_folder = hashlib.sha256(user_id.encode("utf-8")).hexdigest()[:24]
    relative_path = Path(user_folder) / f"{history_id}.csv"
    await asyncio.to_thread(_write_csv, result_root() / relative_path, rows)

    created_at = int(time.time() * 1000)
    record = {
        "history_id": history_id,
        "user_id": user_id,
        "graph_id": graph_id,
        "question": question,
        "sql_query": result.sql_query,
        "ai_response": result.ai_response,
        "row_count": len(rows),
        "preview_json": json.dumps(preview, ensure_ascii=False),
        "csv_path": relative_path.as_posix(),
        "created_at": created_at,
        "result_truncated": result.result_truncated,
    }
    await resolve_stores(db).neo4j.run(
        """
        CREATE (h:QueryHistory)
        SET h = $record
        RETURN h.history_id AS history_id
        """,
        record=record,
    )
    log.info(
        "query history saved history_id=%s rows=%d truncated=%s",
        history_id, len(rows), result.result_truncated,
    )
    return _public_record(record)


def _public_record(record: dict[str, Any]) -> dict[str, Any]:
    item = dict(record)
    item["preview"] = json.loads(item.pop("preview_json", "[]") or "[]")
    item.pop("user_id", None)
    item.pop("csv_path", None)
    return item


async def list_query_history(
    user_id: str, graph_id: str | None = None, *, db=None,
) -> list[dict[str, Any]]:
    """按用户列出最近的成功查询。"""
    records = await resolve_stores(db).neo4j.run(
        """
        MATCH (h:QueryHistory {user_id: $user_id})
        WHERE $graph_id IS NULL OR h.graph_id = $graph_id
        RETURN properties(h) AS item
        ORDER BY h.created_at DESC
        LIMIT $limit
        """,
        user_id=user_id,
        graph_id=graph_id,
        limit=Config.QUERY_HISTORY_LIMIT,
    )
    return [_public_record(record["item"]) for record in records]


async def get_query_history(user_id: str, history_id: str, *, db=None):
    """按所有权读取单条记录，内部包含安全的相对 CSV 路径。"""
    records = await resolve_stores(db).neo4j.run(
        """
        MATCH (h:QueryHistory {user_id: $user_id, history_id: $history_id})
        RETURN properties(h) AS item LIMIT 1
        """,
        user_id=user_id,
        history_id=history_id,
    )
    return records[0]["item"] if records else None
