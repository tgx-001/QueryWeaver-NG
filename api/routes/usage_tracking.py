"""始终开启、与 provider 无关的每次查询用量跟踪。

这有意与可选的 LLM 会话记忆功能（api/memory/memory_tool.py）
保持独立。记忆写入是选择加入的（use_memory），使用统一的
OpenAI-compatible 配置且惰性创建，因此不能用于衡量采用度。本模块
记录每次查询，无论模型端点或 use_memory 标志如何，都写入到
中央 Organizations 节点空间中（该节点空间已经保存了
``User``/``Identity``/``Token``）。

对于每次查询，我们以 fire-and-forget 的方式维护：

* 在 ``User`` 节点上反规范化的计数器 + 活动时间戳
  （``query_count``/``success_count``/``error_count``/``last_active``/
  ``first_query_at``），以便廉价读取。
* 每条查询一个 ``(:UsageEvent)`` 节点，通过 ``(User)-[:PERFORMED]->``
  关联，携带 ``graph_id``/``is_demo``/``success``/``timestamp``，
  用于时间序列、按数据库区分的统计与成功率分析。

写入绝不会阻塞或使请求失败：它们作为后台任务运行，异常被记录并
吞掉，与 ``api.core.pipeline.save_memory_background`` 保持一致。
"""

import asyncio
import base64
import binascii
import hashlib
import logging
from typing import Optional

from api.core.db_resolver import resolve_stores
from api.core.pipeline import background_tasks_var, is_general_graph

# 单次往返：更新 User 计数/时间戳并追加一个 UsageEvent。
# 对 User 使用 MATCH（而非 MERGE），这样未知邮箱会静默地不执行任何
# 操作，而不是从查询路径创建幽灵用户。``timestamp()`` 是 Neo4j 的
# 纪元毫秒，与 Organizations 节点空间中的其他所有时间戳一致。
_RECORD_USAGE_CYPHER = """
MATCH (u:User {email: $email})
SET u.query_count    = coalesce(u.query_count, 0) + 1,
    u.success_count  = coalesce(u.success_count, 0) + (CASE WHEN $success THEN 1 ELSE 0 END),
    u.error_count    = coalesce(u.error_count, 0) + (CASE WHEN $success THEN 0 ELSE 1 END),
    u.last_active    = timestamp(),
    u.first_query_at = coalesce(u.first_query_at, timestamp())
CREATE (u)-[:PERFORMED]->(e:UsageEvent {
    graph_id: $graph_id,
    is_demo: $is_demo,
    success: $success,
    timestamp: timestamp()
})
"""


def _decode_email(user_id: str) -> Optional[str]:
    """从 base64 编码的 ``user_id`` 中恢复用户的邮箱。

    是 ``api/auth/user_management.py`` 中
    ``base64.b64encode(email.encode())`` 的逆操作。输入格式错误时返回
    ``None``，以便调用方跳过跟踪而不是抛出异常。
    """
    if not user_id:
        return None
    try:
        email = base64.b64decode(user_id, validate=True).decode("utf-8")
    except (binascii.Error, ValueError, UnicodeDecodeError):
        logging.warning("Usage tracking: could not decode user_id to email")
        return None
    # b64decode 对填充/长度是宽松的；要求结果形如邮箱
    # 以免格式错误的 id 触发幽灵数据库写入（与 docstring 一致）。
    if "@" not in email:
        logging.warning("Usage tracking: decoded user_id is not a valid email")
        return None
    return email


async def _write_usage(email: str, graph_id: str, is_demo: bool, success: bool, db) -> None:
    """针对 Organizations 节点空间执行单次 Cypher 写入。"""
    stores = resolve_stores(db)
    await stores.neo4j.run(
        _RECORD_USAGE_CYPHER,
        email=email,
        graph_id=graph_id,
        is_demo=is_demo,
        success=success,
    )
    # 结构性日志行，即使在任何读取 API 出现之前，也能让用量对日志
    # 聚合器可见。graph_id 是命名空间化的名称
    # ({base64(email)}_{db})，而 base64 邮箱是可逆的，因此记录一个短
    # 的稳定哈希而不是原始值 —— 这既让用户身份远离日志，也中和了
    # CodeQL 的日志注入向量。
    graph_ref = hashlib.sha256(graph_id.encode()).hexdigest()[:12]
    logging.info(
        "usage_event graph=%s is_demo=%s success=%s",
        graph_ref, is_demo, success,
    )


def record_query_usage_background(
    user_id: str,
    namespaced: str,
    success: bool,
    *,
    db=None,
    task_sink: Optional[set] = None,
) -> None:
    """为一条查询调度 fire-and-forget 的用量跟踪。

    立即返回。该写入作为后台任务运行，其失败被记录但绝不传播，
    因此跟踪绝不会破坏或延迟查询响应。在管道完成时无条件调用 ——
    与 ``use_memory`` 以及 LLM provider 无关。

    参数:
        user_id: Base64 编码的邮箱（路由所使用的命名空间化 id）。
        namespaced: 查询所针对的完全命名空间化的图形名；它已经
            具备 demo 感知能力，因此也可兼作记录的 ``graph_id``。
        success: SQL 执行是否成功（没有执行错误）。
        db: 可选的 Stores 句柄；为 None 时解析为服务器单例。
        task_sink: 可选集合，调度出的任务会被加入其中（并在完成时
            自动移除），以便调用方能在关闭前等待任何进行中的跟踪
            写入。
    """
    email = _decode_email(user_id)
    if email is None:
        return

    is_demo = is_general_graph(namespaced)
    sink = task_sink if task_sink is not None else background_tasks_var.get()

    task = asyncio.create_task(
        _write_usage(email, namespaced, is_demo, success, db)
    )

    if sink is not None:
        sink.add(task)
        task.add_done_callback(sink.discard)

    def _log_done(t: "asyncio.Task") -> None:
        if t.cancelled():
            return
        exc = t.exception()
        if exc is not None:
            logging.error("Usage tracking save failed: %s", exc)  # nosemgrep

    task.add_done_callback(_log_done)
