"""QueryWeaver API 的令牌管理路由。"""

import logging
import secrets
from typing import List

from fastapi import APIRouter, Request, HTTPException, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from api.auth.user_management import token_required
from api.extensions import db

UNAUTHORIZED_RESPONSE = {"description": "Unauthorized - Please log in or provide a valid API token"}

# 路由器
tokens_router = APIRouter(tags=["API Tokens"])

class TokenListItem(BaseModel):
    """令牌列表条目的响应模型"""
    token_id: str
    created_at: int

class TokenListResponse(BaseModel):
    """令牌列表的响应模型"""
    tokens: List[TokenListItem]

@tokens_router.post("/generate", response_model=TokenListItem, responses={
    401: UNAUTHORIZED_RESPONSE
})
@token_required
async def generate_token(request: Request) -> TokenListItem:
    """为已认证用户生成一个新的 API 令牌"""
    try:
        user_email = request.state.user_email

        # 若存在已注册的 Google 回调处理器，则调用它以存储用户数据。
        handler = getattr(request.app.state, "callback_handler", None)
        if handler:
            api_token = secrets.token_urlsafe(32)  # 约 43 个字符，难以猜测

            user_data = {
                "id": user_email,
                "email": user_email,
                "name": "token token",
                "picture": ""
            }

            # 调用已注册的处理器（若为异步则等待）
            persisted = await handler('api', user_data, api_token)
            if not persisted:
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail="Token could not be stored",
                )

            logging.info("Token generated for user: %s", user_email)  # nosemgrep

            return TokenListItem(
                token_id=api_token,
                created_at=0  # 真实时间戳由认证系统在图形数据库中设置
            )

        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Failed to generate token"
        )

    except HTTPException:
        raise
    except Exception as e:
        logging.error("Error generating token: %s", e)  # nosemgrep
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Internal server error"
        ) from e

@tokens_router.get("/list", response_model=TokenListResponse, responses={
    401: UNAUTHORIZED_RESPONSE
})
@token_required
async def list_tokens(request: Request) -> TokenListResponse:
    """列出已认证用户的全部令牌"""
    try:
        user_email = request.state.user_email

        # 从 Neo4j 中的 Organizations 节点空间中获取令牌。
        query = """
        MATCH(:Identity {email:$user_email, provider:'api'})-[:HAS_TOKEN]->(token:Token)
        RETURN token.id AS token_id, token.created_at AS created_at
        """

        records = await db.neo4j.run(query, user_email=user_email)

        tokens = [
            TokenListItem(
                token_id=record["token_id"][-4:],  # 令牌 id 字符串的最后 4 个字符
                created_at=record["created_at"],
            )
            for record in records
        ]
        return TokenListResponse(tokens=tokens)

    except HTTPException:
        raise
    except Exception as e:
        logging.error("Error listing tokens: %s", e)  # nosemgrep
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Internal server error"
        ) from e

@tokens_router.delete("/{token_id}", responses={
    401: UNAUTHORIZED_RESPONSE
})
@token_required
async def delete_token(request: Request, token_id: str) -> JSONResponse:
    """删除已认证用户的特定令牌"""
    try:
        user_email = request.state.user_email

        # 从 Neo4j 中的 Organizations 节点空间中删除令牌。
        delete_query = """
        MATCH (user:Identity {email:$user_email, provider:'api'})-[:HAS_TOKEN]->(token:Token)
        WHERE RIGHT(token.id, 4)=$token_id
        DELETE token
        RETURN count(*) AS deleted_count
        """

        records = await db.neo4j.run(
            delete_query, user_email=user_email, token_id=token_id
        )

        # 净化 token_id 以防范日志注入
        sanitized_token_id = token_id.replace('\n', ' ').replace('\r', ' ') if token_id else 'Unknown'  # pylint: disable=line-too-long
        logging.info("Token deleted for user %s: token_id=%s", user_email, sanitized_token_id)  # nosemgrep pylint: disable=line-too-long

        if records and records[0].get("deleted_count", 0) > 0:
            return JSONResponse(
                status_code=status.HTTP_200_OK,
                content={"message": "Token deleted successfully"}
            )

        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Token not found"
        )

    except HTTPException:
        raise
    except Exception as e:
        logging.error("Error deleting token: %s", e)  # nosemgrep
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Internal server error"
        ) from e
