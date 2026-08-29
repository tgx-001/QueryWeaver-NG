"""text2sql API 的用户管理与认证函数。

Neo4j 迁移：现在 "Organizations" 图形（User/Identity/Token/UsageEvent 节点）
与 schema 图形位于同一个 Neo4j 实例中。标签是互斥的
（User/Identity/Token 与 Database/Table/Column），因此无需 ``graph_id``
过滤；组织认证节点与 schema 节点使用不同标签。
"""

import base64
import logging
import os
import secrets
from functools import wraps
from typing import Tuple, Optional, Dict, Any

from fastapi import Request, HTTPException, status
from pydantic import BaseModel

from api.extensions import db

# 获取用于会话的密钥
SECRET_KEY = os.getenv("FASTAPI_SECRET_KEY")
if not SECRET_KEY:
    SECRET_KEY = secrets.token_hex(32)
    logging.warning(
        "FASTAPI_SECRET_KEY not set, using generated key. Set this in production!"
    )


class IdentityInfo(BaseModel):
    """存储身份信息的数据模型。"""
    identity: Dict[str, Any]
    user: Dict[str, Any]
    new_identity: bool


async def _get_user_info(api_token: str) -> Optional[Dict[str, Any]]:
    """通过 API 令牌从数据库中获取用户信息。"""
    query = """
        MATCH (i:Identity)-[:HAS_TOKEN]->(t:Token {id: $api_token})
        RETURN i.email AS email, i.name AS name, i.picture AS picture,
               (t IS NOT NULL AND timestamp() <= t.expires_at) AS token_valid
    """
    try:
        records = await db.neo4j.run(query, api_token=api_token)
        if records:
            record = records[0]
            if record.get("token_valid"):
                return {
                    "email": record.get("email"),
                    "name": record.get("name"),
                    "picture": record.get("picture"),
                }
            # 为清理删除无效/过期令牌
            await delete_user_token(api_token)
        return None
    except Exception as e:  # pylint: disable=broad-exception-caught
        logging.error("Error fetching user info: %s", e)
        return None


async def delete_user_token(api_token: str):
    """从数据库中删除用户令牌。"""
    try:
        await db.neo4j.run(
            "MATCH (t:Token {id: $api_token}) DETACH DELETE t", api_token=api_token
        )
    except Exception as e:  # pylint: disable=broad-exception-caught
        logging.error("Error deleting user token: %s", e)


async def ensure_user_in_organizations(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    provider_user_id: str,
    email: str,
    name: str,
    provider: str,
    api_token: str,
    picture: str | None = None,
) -> tuple[bool, Optional[IdentityInfo]]:
    """合并身份、用户和令牌；首个返回值表示整个写入是否成功。"""
    validation_result = _validate_user_input(provider_user_id, email, provider)
    if validation_result:
        return validation_result

    try:
        first_name, last_name = _extract_name_parts(name)
        merge_query = _build_user_merge_query()
        query_params = _build_query_params(
            provider,
            provider_user_id,
            email,
            name=name,
            picture=picture,
            first_name=first_name,
            last_name=last_name,
            api_token=api_token,
        )
        records = await db.neo4j.run(merge_query, **query_params)
        return _process_user_result(records, provider, provider_user_id, email, name)

    except (AttributeError, ValueError, KeyError) as e:
        logging.error("Error managing user in Organizations graph: %s", e)
        return False, None
    except (ConnectionError, TimeoutError) as e:
        logging.error("Database connection error managing user: %s", e)
        return False, None
    except Exception as e:  # pylint: disable=broad-exception-caught
        logging.error("Unexpected error managing user: %s", e)
        return False, None


async def update_identity_last_login(provider, provider_user_id):
    """更新现有身份的最近登录时间戳。"""
    if not provider or not provider_user_id:
        logging.error(
            "Missing required parameters: provider=%s, provider_user_id=%s",
            provider, provider_user_id,
        )
        return
    if provider not in ["google", "github", "email"]:
        logging.error("Invalid provider: %s", provider)
        return

    try:
        await db.neo4j.run(
            """
            MATCH (identity:Identity {provider: $provider, provider_user_id: $provider_user_id})
            SET identity.last_login = timestamp()
            """,
            provider=provider, provider_user_id=provider_user_id,
        )
    except Exception as e:  # pylint: disable=broad-exception-caught
        logging.error(
            "Error updating last login for identity %s/%s: %s",
            provider, provider_user_id, e,
        )


def get_token(request: Request) -> Optional[str]:
    """从 cookie、查询参数或 Authorization 请求头中提取 API 令牌。"""
    api_token = request.cookies.get("api_token")
    if api_token:
        return api_token

    api_token = request.query_params.get("api_token")
    if api_token:
        return api_token

    auth_header = request.headers.get("authorization") or request.headers.get("Authorization")
    if auth_header:
        try:
            parts = auth_header.split(None, 1)
            if len(parts) == 2 and parts[0].lower() == "bearer":
                return parts[1].strip()
        except Exception:  # pylint: disable=broad-exception-caught
            pass
    return None


async def validate_user(request: Request) -> Tuple[Optional[Dict[str, Any]], bool]:
    """验证令牌；返回 (user_info, is_authenticated)。"""
    try:
        api_token = get_token(request)
        if not api_token:
            return None, False
        db_info = await _get_user_info(api_token)
        if db_info:
            return db_info, True
        return None, False
    except Exception as e:  # pylint: disable=broad-exception-caught
        logging.error("Unexpected error in validate_user: %s", e)
        return None, False


def token_required(func):
    """用令牌认证保护 FastAPI 路由的装饰器。"""
    @wraps(func)
    async def wrapper(request: Request, *args, **kwargs):
        try:
            user_info, is_authenticated = await validate_user(request)
            if not is_authenticated:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Unauthorized - Please log in or provide a valid API token",
                )
            email = user_info.get("email")
            request.state.user_id = base64.b64encode(email.encode()).decode()
            request.state.user_email = email
            if not request.state.user_id:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Unauthorized - Invalid user",
                )
            return await func(request, *args, **kwargs)
        except HTTPException:
            raise
        except Exception as e:
            logging.error("Unexpected error in token_required: %s", e)
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Unauthorized - Authentication error",
            ) from e

    return wrapper


def token_optional(func):
    """用于需要或不需要认证的路由的装饰器。"""
    @wraps(func)
    async def wrapper(request: Request, *args, **kwargs):
        try:
            user_info, is_authenticated = await validate_user(request)
            if is_authenticated and user_info:
                email = user_info.get("email")
                request.state.user_id = base64.b64encode(email.encode()).decode()
                request.state.user_email = email
            else:
                request.state.user_id = None
                request.state.user_email = None
            return await func(request, *args, **kwargs)
        except Exception as e:  # pylint: disable=broad-exception-caught
            logging.exception("Unexpected error in token_optional: %s", e)
            request.state.user_id = None
            request.state.user_email = None
            return await func(request, *args, **kwargs)

    return wrapper


def _validate_user_input(provider_user_id: str, email: str, provider: str):
    """验证用户创建/更新的输入参数。"""
    if not provider_user_id or not email or not provider:
        return False, None
    if "@" not in email or "." not in email:
        return False, None
    if provider not in ["google", "github", "api", "email"]:
        return False, None
    return None


def _extract_name_parts(name: str) -> tuple:
    """从全名中提取名和姓。"""
    name_parts = (name or "").split(" ", 1) if name else ["", ""]
    first_name = name_parts[0] if len(name_parts) > 0 else ""
    last_name = name_parts[1] if len(name_parts) > 1 else ""
    return first_name, last_name


def _build_user_merge_query() -> str:
    """构建用于用户/身份合并操作的 Cypher 查询。"""
    return """
        MERGE (user:User {email: $email})
        ON CREATE SET
            user.first_name = $first_name,
            user.last_name = $last_name,
            user.created_at = timestamp()

        MERGE (identity:Identity {provider: $provider, provider_user_id: $provider_user_id})
        ON CREATE SET
            identity.email = $email,
            identity.name = $name,
            identity.picture = $picture,
            identity.created_at = timestamp(),
            identity.last_login = timestamp()
        ON MATCH SET
            identity.email = $email,
            identity.name = $name,
            identity.picture = $picture,
            identity.last_login = timestamp()

        MERGE (identity)-[:AUTHENTICATES]->(user)

        MERGE (token:Token {id: $api_token})
        ON CREATE SET
            token.created_at = timestamp(),
            token.expires_at = timestamp() + 86400000

        MERGE (identity)-[:HAS_TOKEN]->(token)

        RETURN
            identity.provider AS provider,
            identity.provider_user_id AS provider_user_id,
            identity.email AS identity_email,
            identity.name AS identity_name,
            identity.picture AS picture,
            user.email AS user_email,
            user.first_name AS first_name,
            user.last_name AS last_name,
            identity.created_at = identity.last_login AS is_new_identity
        """


def _build_query_params(  # pylint: disable=too-many-arguments
    provider: str,
    provider_user_id: str,
    email: str,
    *,
    name: str,
    picture: str | None = None,
    first_name: str,
    last_name: str,
    api_token: str
) -> dict:
    """构建数据库操作的查询参数。"""
    return {
        "provider": provider,
        "provider_user_id": provider_user_id,
        "email": email,
        "name": name,
        "picture": picture,
        "first_name": first_name,
        "last_name": last_name,
        "api_token": api_token,
    }


def _process_user_result(
    records, provider: str, provider_user_id: str, email: str, name: str
):
    """处理 Neo4j 结果并返回 (is_new_user, IdentityInfo-like dict)。"""
    if records:
        record = records[0]
        identity = {
            "provider": record.get("provider"),
            "provider_user_id": record.get("provider_user_id"),
            "email": record.get("identity_email"),
            "name": record.get("identity_name"),
            "picture": record.get("picture"),
        }
        user = {
            "email": record.get("user_email"),
            "first_name": record.get("first_name"),
            "last_name": record.get("last_name"),
        }
        is_new_identity = bool(record.get("is_new_identity"))

        if is_new_identity:
            logging.info(
                "NEW IDENTITY LINKED TO USER: provider=%s, provider_user_id=%s, email=%s, name=%s",
                provider, provider_user_id, email, name,
            )
            return True, {"identity": identity, "user": user, "new_identity": is_new_identity}

        logging.info("Existing identity found: provider=%s, email=%s", provider, email)
        # 已有身份不是失败：上面的同一条原子 MERGE 已创建/刷新本次 Token。
        # 是否新建身份由 ``new_identity`` 单独表达，不能复用 success 布尔值，
        # 否则所有已注册用户的再次登录都会被回调层错误拒绝。
        return True, {"identity": identity, "user": user, "new_identity": is_new_identity}

    logging.error("Failed to create/update identity and user: email=%s", email)
    return False, None
