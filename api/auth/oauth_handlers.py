"""Google 与 GitHub 认证的 OAuth 信号处理器。

轻量级处理器被存储在 FastAPI 应用状态上，以便路由回调在处理 OAuth
响应时能够调用它们。
"""

import logging
from typing import Dict, Any

from fastapi import FastAPI
from authlib.integrations.starlette_client import OAuth

from .user_management import ensure_user_in_organizations


def setup_oauth_handlers(app: FastAPI, oauth: OAuth):
    """为 Google 和 GitHub 设置 OAuth 处理器。"""

    # 将 oauth 存储在应用状态中以供路由访问
    app.state.oauth = oauth

    async def handle_callback(provider: str, user_info: Dict[str, Any], api_token: str):
        """处理 Provider 的 OAuth 回调处理"""
        try:
            user_id = user_info.get("id")
            email = user_info.get("email")
            name = user_info.get("name")

            # 验证必填字段
            if not user_id or not email:
                logging.error("Missing required fields from %s OAuth response", provider)
                return False

            # 检查身份是否存在于 Organizations 图形中，不存在则创建
            success, _ = await ensure_user_in_organizations(
                user_id,
                email,
                name,
                provider,
                api_token,
                user_info.get("picture"),
            )

            return bool(success)
        except Exception as exc:  # 捕获异常以便记录日志, pylint: disable=broad-exception-caught
            logging.error("Error handling %s OAuth callback: %s", provider, exc)
            return False

    # 将处理器存储在应用状态中，供路由回调使用
    app.state.callback_handler = handle_callback
