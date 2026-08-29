"""OpenAI-compatible 模型端点的稳定错误契约。"""


class ModelServiceError(Exception):
    """可安全呈现给客户端的模型服务错误基类。"""

    code = "model_unavailable"
    public_message = (
        "模型服务调用失败。请检查 API Key、Base URL、模型名称及服务状态后重试。"
    )

    def __init__(self, *, status_code: int | None = None):
        super().__init__(self.public_message)
        self.status_code = status_code


class ModelQuotaError(ModelServiceError):
    """模型额度、账户余额或仅免费额度模式阻止了调用。"""

    code = "model_quota_exhausted"
    public_message = (
        "模型服务额度已耗尽。请在模型平台补充额度、关闭“仅使用免费额度”模式，"
        "或更换仍有额度的模型后重试。"
    )


class ModelAuthenticationError(ModelServiceError):
    """模型端点拒绝了凭据或当前模型权限。"""

    code = "model_authentication_failed"
    public_message = (
        "模型服务鉴权失败。请检查 API Key、Base URL 以及当前模型的访问权限。"
    )


class ModelRateLimitError(ModelServiceError):
    """模型服务触发请求或 Token 限流。"""

    code = "model_rate_limited"
    public_message = "模型服务当前触发限流。请稍后重试，或在模型平台提高调用限额。"


class ModelTimeoutError(ModelServiceError):
    """应用层硬超时到期，且底层请求已被取消。"""

    code = "model_timeout"
    public_message = (
        "模型服务请求超时。请检查端点连通性和模型状态后重试；系统未自动假定问题相关。"
    )


def classify_model_error(exc: Exception) -> ModelServiceError:
    """把供应商/LiteLLM 异常归一化为稳定且不泄密的错误类型。"""
    message = str(exc).lower()
    status_code = getattr(exc, "status_code", None)

    quota_markers = (
        "allocationquota.freetieronly",
        "free quota exhausted",
        "free allocated quota exceeded",
        "insufficient_quota",
        "quota exhausted",
        "quota exceeded",
        "余额不足",
        "额度已耗尽",
    )
    if any(marker in message for marker in quota_markers):
        return ModelQuotaError(status_code=status_code)

    authentication_markers = (
        "authentication",
        "invalid api key",
        "incorrect api key",
        "unauthorized",
        "permission denied",
    )
    if status_code == 401 or any(marker in message for marker in authentication_markers):
        return ModelAuthenticationError(status_code=status_code)

    rate_limit_markers = (
        "rate limit",
        "rate_limit",
        "too many requests",
        "tpm limit",
        "rpm limit",
    )
    if status_code == 429 or any(marker in message for marker in rate_limit_markers):
        return ModelRateLimitError(status_code=status_code)

    return ModelServiceError(status_code=status_code)
