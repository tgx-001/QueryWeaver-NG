"""text2sql API 的设置与配置路由。"""

import asyncio
import logging
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from litellm import acompletion

from api.auth.user_management import token_required
from api.config import Config, openai_compatible_model
from api.model_errors import (
    ModelAuthenticationError,
    ModelQuotaError,
    ModelRateLimitError,
    ModelServiceError,
    ModelTimeoutError,
    classify_model_error,
)
from api.routes.tokens import UNAUTHORIZED_RESPONSE

settings_router = APIRouter(tags=["Settings"])


def _sanitize_for_log(value: str) -> str:
    """移除可能促成日志注入的控制字符。"""
    return str(value).replace("\r", "").replace("\n", "").replace("\t", " ")


class ValidateKeyRequest(BaseModel):
    """用于 OpenAI-compatible 端点验证的请求模型。"""
    api_key: str
    base_url: str | None = None
    model: str
    vendor: str | None = None  # 迁移期接收但忽略


@settings_router.post("/validate-api-key", responses={401: UNAUTHORIZED_RESPONSE})
@token_required
async def validate_api_key(request: Request, data: ValidateKeyRequest):  # pylint: disable=too-many-return-statements,unused-argument
    """
    通过发起一次简单的测试请求验证 OpenAI-compatible 端点。
    此端点不存储密钥，仅验证它。
    """
    api_key = data.api_key.strip()
    base_url = (data.base_url or Config.LLM_BASE_URL).strip()
    model = data.model.strip()

    if not api_key:
        return JSONResponse(
            content={"valid": False, "error": "API key is required"},
            status_code=400
        )

    if not model:
        return JSONResponse(
            content={"valid": False, "error": "Model name is required"},
            status_code=400
        )
    if not base_url.startswith(("http://", "https://")):
        return JSONResponse(
            content={"valid": False, "error": "Base URL must use http:// or https://"},
            status_code=400
        )

    try:
        validation_timeout = min(Config.LLM_REQUEST_TIMEOUT_SECONDS, 20.0)
        test_response = await asyncio.wait_for(
            acompletion(
                model=openai_compatible_model(model),
                messages=[{"role": "user", "content": "test"}],
                max_tokens=1,
                api_key=api_key,
                api_base=base_url,
                timeout=validation_timeout,
                max_retries=0,
            ),
            timeout=validation_timeout,
        )

        # 若没有异常走到这里，说明密钥有效
        if test_response and test_response.choices:
            return JSONResponse(
                content={"valid": True},
                status_code=200
            )
        return JSONResponse(
            content={"valid": False, "error": "Invalid API key"},
            status_code=401
        )

    except Exception as exc:  # pylint: disable=broad-except
        if isinstance(exc, (TimeoutError, asyncio.TimeoutError)):
            model_error = ModelTimeoutError()
        elif isinstance(exc, ModelServiceError):
            model_error = exc
        else:
            model_error = classify_model_error(exc)
        logging.warning(
            "OpenAI-compatible endpoint validation failed model=%s code=%s",
            _sanitize_for_log(model),
            model_error.code,
        )

        # 返回稳定且可操作的消息，绝不暴露供应商响应或凭据。
        if isinstance(model_error, ModelAuthenticationError):
            return JSONResponse(
                content={"valid": False, "error": model_error.public_message,
                         "error_code": model_error.code},
                status_code=401
            )
        if isinstance(model_error, (ModelQuotaError, ModelRateLimitError)):
            return JSONResponse(
                content={"valid": False, "error": model_error.public_message,
                         "error_code": model_error.code},
                status_code=429
            )
        if isinstance(model_error, ModelTimeoutError):
            return JSONResponse(
                content={"valid": False, "error": model_error.public_message,
                         "error_code": model_error.code},
                status_code=504,
            )
        return JSONResponse(
            content={"valid": False, "error": model_error.public_message,
                     "error_code": model_error.code},
            status_code=502
        )
