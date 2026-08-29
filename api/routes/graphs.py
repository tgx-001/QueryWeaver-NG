"""text2sql API 的图形相关路由。"""

import json
import logging
from fastapi import APIRouter, Request, HTTPException, UploadFile, File
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel

from api.core.schema_loader import list_databases
from api.core.text2sql import (
    ChatRequest,
    ConfirmRequest,
    _Final,
    delete_database,
    get_schema,
    refresh_database_schema,
    run_confirmed,
    run_query,
)
from api.core.pipeline import (
    GENERAL_PREFIX,
    MESSAGE_DELIMITER,
    is_general_graph,
    resolve_graph_name,
    validate_and_truncate_chat,
    validate_custom_model,
)
from api.core.errors import GraphNotFoundError, InternalError, InvalidArgumentError
from api.graph import get_user_rules, set_user_rules
from api.auth.user_management import token_required
from api.routes.tokens import UNAUTHORIZED_RESPONSE
from api.routes.usage_tracking import record_query_usage_background
from api.history import save_query_history

graphs_router = APIRouter(tags=["Graphs & Databases"])


async def _serialize_pipeline(gen, *, user_id, namespaced, question):
    """将管道事件序列化为线上格式，并在 ``_Final`` 处停止。

    纯粹的编码循环 —— 此处不做异常处理。每个路由处理器都将其迭代
    包装在自己的 ``try/except`` 中，因此宽泛的 except（发出通用的错误
    事件而不泄漏堆栈数据）位于 CodeQL 已经接受的职责函数中，而不是
    放在共享的辅助函数里。

    始终开启的用量跟踪放在路由层（而非 ``api/core``），以便它随托管
    应用一起发布，绝不进入 PyPI SDK。每次查询只记录一条事件，该事件
    源自最终的 ``QueryResult`` —— 跳过 destructive 确认提示，因为它
    尚没有结果（``/confirm`` 调用会记录那次查询）。
    """
    final = None
    async for event in gen:
        if isinstance(event, _Final):
            final = event.value
            break
        yield json.dumps(event) + MESSAGE_DELIMITER
    if final is not None and not final.requires_confirmation:
        # "成功" 表示一条有效查询且运行时无错误。仅有 error_message 为
        # None 还不够：离题/无法转换为 SQL 的结果带有 is_valid=False 且
        # 没有错误，它们绝不能虚增 success_count。
        record_query_usage_background(
            user_id, namespaced,
            success=final.is_valid and final.error_message is None,
        )
        if final.is_valid and final.error_message is None and final.sql_query.strip():
            try:
                await save_query_history(
                    user_id, namespaced, question, final,
                )
            except Exception:  # pylint: disable=broad-exception-caught
                logging.exception("Failed to persist successful query history")


class GraphData(BaseModel):
    """图形数据模型。

    Args:
        BaseModel (_type_): _description_
    """

    database: str


@graphs_router.get(
    "",
    operation_id="list_databases",
    tags=["mcp_tool"],
    responses={401: UNAUTHORIZED_RESPONSE}
)
@token_required
async def list_graphs(request: Request):
    """
    列出已认证用户可用的所有图形/数据库。
    需要认证。
    """
    graphs = await list_databases(request.state.user_id, GENERAL_PREFIX)
    return JSONResponse(content=graphs)


@graphs_router.get(
    "/{graph_id}/data",
    operation_id="database_schema",
    tags=["mcp_tool"],
    responses={401: UNAUTHORIZED_RESPONSE}
)
@token_required
async def get_graph_data(
    request: Request, graph_id: str
):  # pylint: disable=too-many-locals,too-many-branches
    """返回指定数据库 schema 的所有节点和边。
    需要认证。

        args:
            graph_id (str): 要查询的图形 ID（数据库名）。
    """

    try:
        schema = await get_schema(request.state.user_id, graph_id)
        return JSONResponse(content=schema)
    except GraphNotFoundError as gnfe:
        logging.warning("Graph not found: %s", str(gnfe))
        return JSONResponse(content={"error": "Database not found"}, status_code=404)
    except InternalError as ie:
        logging.error("Internal error getting schema: %s", str(ie))
        return JSONResponse(
            content={"error": "Failed to retrieve database schema"},
            status_code=500
        )


@graphs_router.post("", responses={401: UNAUTHORIZED_RESPONSE})
@token_required
async def load_graph(
    request: Request, data: GraphData = None, file: UploadFile = File(None)
):  # pylint: disable=unused-argument
    """
    此路由用于将图形数据加载到数据库中。
    它期望以下任意一种：
    - JSON 负载 (application/json)
    - 文件上传 (multipart/form-data)
    - XML 负载 (application/xml 或 text/xml)
    """

    # ✅ 处理 JSON 负载
    if data:  # pylint: disable=no-else-raise
        raise HTTPException(status_code=501, detail="JSONLoader is not implemented yet")
    # ✅ 处理文件上传
    elif file:
        filename = file.filename

        # ✅ 检查文件是否为 JSON
        if filename.endswith(".json"):  # pylint: disable=no-else-raise
            raise HTTPException(
                status_code=501, detail="JSONLoader is not implemented yet"
            )

        # ✅ 检查文件是否为 XML
        elif filename.endswith(".xml"):
            raise HTTPException(
                status_code=501, detail="ODataLoader is not implemented yet"
            )

        # ✅ 检查文件是否为 csv
        elif filename.endswith(".csv"):
            raise HTTPException(
                status_code=501, detail="CSVLoader is not implemented yet"
            )
        else:
            raise HTTPException(status_code=415, detail="Unsupported file type")
    else:
        raise HTTPException(status_code=415, detail="Unsupported Content-Type")


@graphs_router.post(
    "/{graph_id}",
    operation_id="query_database",
    tags=["mcp_tool"],
    responses={401: UNAUTHORIZED_RESPONSE}
)
@token_required
async def query_graph(
    request: Request, graph_id: str, chat_data: ChatRequest
):  # pylint: disable=too-many-statements
    """
    使用给定的 graph_id 和 chat_data 查询数据库。
    需要认证。

        Args:
            graph_id (str): 要查询的图形 ID。
            chat_data (ChatRequest): 包含用户查询与上下文的聊天数据。
    """
    # 及早验证：``run_query`` 是异步生成器，因此其函数体（包括
    # ``validate_and_truncate_chat``/``graph_name``）只在 StreamingResponse
    # 被迭代时才运行。要在把流交给响应之前以 HTTP 400 暴露客户端错误，
    # 需要进行一次同步检查。
    try:
        namespaced = await resolve_graph_name(request.state.user_id, graph_id)
        validate_and_truncate_chat(chat_data)
        validate_custom_model(getattr(chat_data, "custom_model", None))
    except InvalidArgumentError as iae:
        logging.warning("Invalid argument in query: %s", str(iae))
        return JSONResponse(content={"error": "Invalid query request"}, status_code=400)

    async def stream():
        try:
            async for chunk in _serialize_pipeline(
                run_query(request.state.user_id, graph_id, chat_data),
                user_id=request.state.user_id, namespaced=namespaced,
                question=chat_data.chat[-1],
            ):
                yield chunk
        except Exception:  # pylint: disable=broad-exception-caught
            # 不要泄漏堆栈跟踪（CodeQL：经异常造成的信息暴露）。
            # 在内部记录日志；发出通用错误事件。
            logging.exception("Streaming query failed")
            # 管道在到达 _Final 之前崩溃，因此 _serialize_pipeline 没有
            # 记录 —— 在这里把这次尝试计为一次失败。
            record_query_usage_background(
                request.state.user_id, namespaced, success=False
            )
            yield json.dumps({
                "type": "error",
                "final_response": True,
                "message": "Internal error while processing query",
            }) + MESSAGE_DELIMITER

    return StreamingResponse(stream(), media_type="application/json")


@graphs_router.post("/{graph_id}/confirm", responses={401: UNAUTHORIZED_RESPONSE})
@token_required
async def confirm_destructive_operation(
    request: Request,
    graph_id: str,
    confirm_data: ConfirmRequest,
):
    """
    处理用户对 destructive SQL 操作的确认。
    需要认证。
    """

    # 及早验证 —— 参见上面查询端点的说明。
    try:
        namespaced = await resolve_graph_name(request.state.user_id, graph_id)
        if is_general_graph(namespaced):
            raise InvalidArgumentError(
                "Destructive operations are not allowed on demo graphs"
            )
        if not (getattr(confirm_data, "sql_query", "") or "").strip():
            raise InvalidArgumentError("No SQL query provided")
        validate_custom_model(getattr(confirm_data, "custom_model", None))
    except InvalidArgumentError as iae:
        logging.warning("Invalid argument in destructive operation: %s", str(iae))
        return JSONResponse(content={"error": "Invalid confirmation request"}, status_code=400)

    async def stream():
        try:
            async for chunk in _serialize_pipeline(
                run_confirmed(request.state.user_id, graph_id, confirm_data),
                user_id=request.state.user_id, namespaced=namespaced,
                question=(confirm_data.chat[-1] if confirm_data.chat else "Confirmed SQL operation"),
            ):
                yield chunk
        except Exception:  # pylint: disable=broad-exception-caught
            # 参见上面查询端点的说明（CodeQL）。
            logging.exception("Streaming confirmed-destructive query failed")
            # 管道在到达 _Final 之前崩溃 —— 在这里记录这次失败的尝试。
            record_query_usage_background(
                request.state.user_id, namespaced, success=False
            )
            yield json.dumps({
                "type": "error",
                "final_response": True,
                "message": "Internal error while processing confirmation",
            }) + MESSAGE_DELIMITER

    return StreamingResponse(stream(), media_type="application/json")


@graphs_router.post("/{graph_id}/refresh", responses={401: UNAUTHORIZED_RESPONSE})
@token_required
async def refresh_graph_schema(request: Request, graph_id: str):
    """
    手动从数据库刷新图形 schema。
    若用户怀疑图形与数据库不同步，此端点允许其手动触发 schema 刷新。
    将进度步骤作为一系列 JSON 消息进行流式输出。
    """
    try:
        generator = await refresh_database_schema(request.state.user_id, graph_id)
        return StreamingResponse(generator, media_type="application/json")
    except (InternalError, InvalidArgumentError) as e:
        # 在内部记录详细错误，向用户发送通用消息
        if isinstance(e, InternalError):
            logging.error("Internal error refreshing schema: %s", str(e))
            error_message = "Failed to refresh database schema"
            status_code = 500
        else:
            logging.warning("Invalid argument refreshing schema: %s", str(e))
            error_message = "Invalid request to refresh schema"
            status_code = 400
        return JSONResponse(content={"error": error_message}, status_code=status_code)


@graphs_router.delete("/{graph_id}", responses={401: UNAUTHORIZED_RESPONSE})
@token_required
async def delete_graph(request: Request, graph_id: str):
    """删除指定图形（按用户命名空间隔离）。

    这将尝试删除属于已认证用户的 Neo4j/Chroma 数据库作用域。客户端使用的图形 id
    会被去除命名空间，并使用请求状态中的用户 id 重新进行命名空间化。
    """

    try:
        result = await delete_database(request.state.user_id, graph_id)
        return JSONResponse(content=result)

    except InvalidArgumentError as iae:
        logging.warning("Invalid argument in delete: %s", str(iae))
        return JSONResponse(content={"error": "Invalid delete request"}, status_code=400)
    except GraphNotFoundError as gnfe:
        logging.warning("Graph not found for deletion: %s", str(gnfe))
        return JSONResponse(content={"error": "Database not found"}, status_code=404)
    except InternalError as ie:
        logging.error("Internal error deleting database: %s", str(ie))
        return JSONResponse(
            content={"error": "Failed to delete database"},
            status_code=500
        )


class UserRulesRequest(BaseModel):
    """用户规则请求模型。"""
    user_rules: str


@graphs_router.get("/{graph_id}/user-rules", responses={401: UNAUTHORIZED_RESPONSE})
@token_required
async def get_graph_user_rules(request: Request, graph_id: str):
    """获取指定图形的用户规则。"""
    try:
        full_graph_id = await resolve_graph_name(request.state.user_id, graph_id)
        user_rules = await get_user_rules(full_graph_id)
        logging.info("Retrieved user rules length: %d", len(user_rules) if user_rules else 0)
        return JSONResponse(content={"user_rules": user_rules})
    except GraphNotFoundError:
        return JSONResponse(content={"error": "Database not found"}, status_code=404)
    except Exception as e:  # pylint: disable=broad-exception-caught
        logging.error("Error getting user rules: %s", str(e))
        return JSONResponse(content={"error": "Failed to get user rules"}, status_code=500)


@graphs_router.put("/{graph_id}/user-rules", responses={401: UNAUTHORIZED_RESPONSE})
@token_required
async def update_graph_user_rules(request: Request, graph_id: str, data: UserRulesRequest):
    """更新指定图形的用户规则。"""
    try:
        # 防止修改演示数据库的规则
        if GENERAL_PREFIX and graph_id.startswith(GENERAL_PREFIX):
            return JSONResponse(
                content={"error": "Rules cannot be modified for demo databases"},
                status_code=403
            )

        logging.info(
            "Received request to update user rules, content length: %d", len(data.user_rules)
        )
        full_graph_id = await resolve_graph_name(request.state.user_id, graph_id)
        await set_user_rules(full_graph_id, data.user_rules)
        logging.info("User rules updated successfully")
        return JSONResponse(content={"success": True, "user_rules": data.user_rules})
    except GraphNotFoundError:
        logging.error("Graph not found")
        return JSONResponse(content={"error": "Database not found"}, status_code=404)
    except Exception as e:  # pylint: disable=broad-exception-caught
        logging.error("Error updating user rules: %s", str(e))
        return JSONResponse(content={"error": "Failed to update user rules"}, status_code=500)
