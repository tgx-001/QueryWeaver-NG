"""text2sql API 的数据库连接路由。"""

import logging
import json
import time
from typing import AsyncGenerator, Optional
from urllib.parse import urlparse

from pydantic import BaseModel

from api.core.db_resolver import resolve_stores
from api.core.errors import InvalidArgumentError
from api.core.pipeline import MESSAGE_DELIMITER, get_database_type_and_loader
from api.loaders.base_loader import BaseLoader
from api.core.result_models import DatabaseConnection


class DatabaseConnectionRequest(BaseModel):
    """数据库连接请求模型。

    Args:
        BaseModel (_type_): _description_
    """

    url: str

def _step_start(steps_counter: int) -> dict[str, str]:
    """产生起始步骤的消息。"""
    return {
        "type": "reasoning_step",
        "message": f"Step {steps_counter}: Starting database connection",
    }

_KNOWN_DB_SCHEMES = ("postgresql://", "postgres://", "mysql://", "snowflake://")


def _step_detect_db_type(steps_counter: int, url: str) -> tuple[type[BaseLoader], dict[str, str]]:
    """产生数据库类型检测步骤的消息。

    严格校验 URL scheme —— 与 ``get_database_type_and_loader`` 的
    服务器路径默认回退到 PostgreSQL 不同，schema 加载必须用干净的
    ``InvalidArgumentError`` 拒绝 ``sqlite://``/``invalid://`` 等，
    而不是将它们错误分类。
    """
    if not url or not any(url.lower().startswith(s) for s in _KNOWN_DB_SCHEMES):
        raise InvalidArgumentError("Invalid database URL format")

    db_type, loader = get_database_type_and_loader(url)
    if loader is None or db_type is None:
        raise InvalidArgumentError("Invalid database URL format")

    return loader, {
        "type": "reasoning_step",
        "message": f"Step {steps_counter}: Detected database type: {db_type}. "
        "Attempting to load schema...",
    }


async def _step_attempt_load(
    steps_counter: int, loader: type[BaseLoader], user_id: str, url: str, db=None,
) -> AsyncGenerator[dict[str, str | bool], None]:
    """产生尝试加载 schema 步骤的消息。"""
    success, result = [False, ""]
    try:
        load_start = time.perf_counter()
        async for progress in loader.load(user_id, url, db=db):
            success, result = progress
            if success:
                steps_counter += 1
                yield {
                    "type": "reasoning_step",
                    "message": f"Step {steps_counter}: {result}",
                }
            else:
                break

        load_elapsed = time.perf_counter() - load_start
        logging.info("Database load attempt finished in %.2f seconds", load_elapsed)

        if success:
            yield {
                "type": "final_result",
                "success": True,
                "message": "Database connected and schema loaded successfully",
            }
        else:
            # 不要流式传输完整的内部结果；给出更上层的错误
            logging.error("Database loader failed: %s", str(result))  # nosemgrep
            yield {"type": "error", "message": "Failed to load database schema"}
    except Exception as e:  # pylint: disable=broad-exception-caught
        logging.exception("Error while loading database schema: %s", str(e))
        yield {"type": "error", "message": "Error connecting to database"}


def _step_result(result) -> str:
    """产生最终结果的消息。"""
    return json.dumps(result) + MESSAGE_DELIMITER


async def load_database(url: str, user_id: str, db=None):
    """
    接受包含数据库 URL 的 JSON 载荷并尝试连接。
    支持 PostgreSQL、MySQL 和 Snowflake 数据库。
    将进度步骤以一系列由 MESSAGE_DELIMITER 分隔的 JSON 消息形式流式输出。
    """

    # 校验 URL 格式
    if len(url.strip()) == 0:
        raise InvalidArgumentError("Invalid URL format")

    async def generate():
        overall_start = time.perf_counter()
        steps_counter = 0
        try:
            # 步骤 1：开始
            steps_counter += 1
            result = _step_start(steps_counter)
            yield _step_result(result)

            # 步骤 2：确定类型
            steps_counter += 1
            loader, result = _step_detect_db_type(steps_counter, url)
            yield _step_result(result)

            # 步骤 3：使用 loader 尝试加载 schema
            async for progress in _step_attempt_load(
                steps_counter, loader, user_id, url, db=db,
            ):
                yield _step_result(progress)

        except InvalidArgumentError as ia:
            logging.warning("Invalid argument in load_database: %s", str(ia))
            yield _step_result({"type": "error", "message": "Invalid database connection request"})
        except Exception as e:  # pylint: disable=broad-exception-caught
            logging.exception("Unexpected error in connect_database stream: %s", str(e))
            yield _step_result({"type": "error", "message": "Internal server error"})
        finally:
            overall_elapsed = time.perf_counter() - overall_start
            logging.info(
                "connect_database processing completed - Total time: %.2f seconds",
                overall_elapsed,
            )

    return generate()


async def list_databases(user_id: str, general_prefix: Optional[str] = None, db=None) -> list[str]:
    """
    此路由用于列出数据库中可用的所有图（数据库名称）。
    """
    user_graphs = await resolve_stores(db).neo4j.list_graph_ids()

    # 仅包含以 user_id + '_' 开头的图，并去除该前缀
    filtered_graphs = [
        graph[len(f"{user_id}_") :]
        for graph in user_graphs
        if graph.startswith(f"{user_id}_")
    ]

    if general_prefix:
        demo_graphs = [
            graph for graph in user_graphs if graph.startswith(general_prefix)
        ]
        filtered_graphs = filtered_graphs + demo_graphs

    # 私有图优先；若用户数据库恰好与公共演示图同名，避免向客户端返回两个
    # 无法区分的 id。后续 resolve_graph_name 会把该 id 解析到私有图。
    return list(dict.fromkeys(filtered_graphs))


# =============================================================================
# SDK 非流式函数
# =============================================================================

async def load_database_sync(url: str, user_id: str, db=None):
    """
    加载数据库 schema 并返回结构化结果（非流式）。

    SDK 友好版本，返回 DatabaseConnection 而不是进行流式传输。

    Args:
        url: 数据库连接 URL（PostgreSQL 或 MySQL）。
        user_id: 用于命名空间的用户标识符。
        db: 可选的 Stores 句柄；回退到服务器单例。

    Returns:
        带连接状态的 DatabaseConnection。
    """
    # 校验 URL 格式
    if not url or len(url.strip()) == 0:
        raise InvalidArgumentError("Invalid URL format")

    # 确定数据库类型和 loader。``sdk_only=True`` 会用干净的
    # InvalidArgumentError 拒绝 snowflake 和未知 scheme，而不是在
    # 未安装 snowflake 额外依赖时暴露一个 ImportError。
    _, loader = get_database_type_and_loader(url, sdk_only=True)
    if loader is None:
        raise InvalidArgumentError("Invalid database URL format. Must be PostgreSQL or MySQL.")

    success = False

    try:
        async for progress_success, _progress_message in loader.load(user_id, url, db=db):
            success = progress_success

        if success:
            # SDK 调用方会把未加前缀的 database_id 传回 query/delete 等操作，
            # 在那里 graph_name(user_id, db_name) 会重新应用 user_id 前缀。
            # urlparse.path 可能带有尾部斜杠或 schema/path 分隔符
            # （例如 ``/mydb/``），而查询字符串已被 urlparse 从 .path 中剥离
            # —— 但畸形 URL 可能产生空的 .path，因此我们回退到拆分原始 URL。
            db_name = urlparse(url).path.strip("/").split("/")[0]
            if not db_name:
                db_name = url.rsplit("/", 1)[-1].split("?")[0].split("#")[0]

            return DatabaseConnection(
                database_id=db_name,
                success=True,
                message="Database connected and schema loaded successfully",
            )

        return DatabaseConnection(
            database_id="",
            success=False,
            message="Failed to load database schema",
        )

    except (ConnectionError, OSError) as e:
        logging.exception("Error loading database: %s", str(e))
        return DatabaseConnection(
            database_id="",
            success=False,
            message="Error connecting to database",
        )
