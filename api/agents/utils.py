"""Agent 的工具函数。

模型调用与解析契约见 docs/06-agents.md：
- ``run_completion`` 使用 LiteLLM 原生异步调用并施加应用层硬超时。
- ``parse_response`` 用 ``FALLBACK`` 字典填充每个契约字段，因此格式错误的
  LLM 响应在下游永远不会抛出 ``KeyError``。
"""

import asyncio
import dataclasses
import json
from typing import Any, Dict, List

from litellm import acompletion

from api.config import Config, openai_compatible_model
from api.model_errors import (
    ModelAuthenticationError,
    ModelQuotaError,
    ModelServiceError,
    ModelTimeoutError,
    classify_model_error,
)


# 应用层模型重试契约：一次初始调用 + 最多三次重试。LiteLLM 自身的
# ``max_retries`` 始终保持为 0，避免 SDK 重试与这里的退避策略叠加。
MODEL_MAX_RETRIES = 3
MODEL_TOTAL_ATTEMPTS = MODEL_MAX_RETRIES + 1
MODEL_RETRY_BACKOFF_SECONDS = (1.0, 2.0, 4.0)


@dataclasses.dataclass(frozen=True, slots=True)
class RetryPolicy:
    """Per-stage transport/format attempt policy."""

    max_retries: int
    backoff_seconds: tuple[float, ...] = ()

    def __post_init__(self) -> None:
        if self.max_retries < 0:
            raise ValueError("max_retries must be non-negative")
        if len(self.backoff_seconds) < self.max_retries:
            raise ValueError("backoff_seconds must cover every retry")
        if any(value < 0 for value in self.backoff_seconds):
            raise ValueError("backoff seconds must be non-negative")

    @property
    def total_attempts(self) -> int:
        return self.max_retries + 1


LEGACY_RETRY_POLICY = RetryPolicy(
    MODEL_MAX_RETRIES, MODEL_RETRY_BACKOFF_SECONDS,
)


# These policies are intentionally kept in one place.  Agent-level loops that
# also validate a structured response use the same budget for transport and
# format failures; ``run_completion(application_retries=False)`` then performs
# exactly one provider call per loop iteration.  This prevents a format retry
# from multiplying an inner transport retry loop.
ROLE_RETRY_POLICIES = {
    "relevancy": RetryPolicy(1, (0.5,)),
    "analysis": RetryPolicy(1, (1.0,)),
    # Best-effort SQL is an opt-in, bounded recovery path.  It gets one
    # feedback retry, but never inherits the legacy 1+3 transport loop.
    "analysis_fallback": RetryPolicy(1, (1.0,)),
    # Response formatting has a deterministic template fallback, so a model
    # retry is deliberately not spent on the critical path.
    "response": RetryPolicy(0, ()),
    "follow_up": RetryPolicy(0, ()),
    # The outer Healer loop owns the repair-attempt budget.  An inner provider
    # retry would multiply that budget, so only the explicit ``repair`` role
    # receives one transport retry.
    "healer": RetryPolicy(0, ()),
    "repair": RetryPolicy(1, (1.0,)),
    "semantic_repair": RetryPolicy(1, (1.0,)),
    "schema_replan": RetryPolicy(1, (0.5,)),
    "judge": RetryPolicy(1, (1.0,)),
}


def retry_policy_for_role(role: str) -> RetryPolicy:
    """Return role policy while preserving the legacy default behavior."""

    if not getattr(Config, "STAGE_RETRY_POLICIES_ENABLED", False):
        return LEGACY_RETRY_POLICY
    normalized_role = str(role or "").strip().lower().replace("-", "_")
    aliases = {
        "formatter": "response",
        "response_formatter": "response",
        "followup": "follow_up",
        "semanticrepair": "semantic_repair",
        "sql_repair": "repair",
    }
    normalized_role = aliases.get(normalized_role, normalized_role)
    # Unknown roles get the conservative one-retry policy used by the initial
    # rollout.  Callers should nevertheless pass a named role so accidental
    # changes are visible in trace/test assertions.
    return ROLE_RETRY_POLICIES.get(
        normalized_role, RetryPolicy(1, (1.0,)),
    )


async def sleep_for_retry(policy: RetryPolicy, retry_number: int) -> None:
    """Sleep according to one explicit stage policy."""

    if retry_number < 1 or retry_number > policy.max_retries:
        raise ValueError("retry_number is outside the retry policy")
    await asyncio.sleep(policy.backoff_seconds[retry_number - 1])


# AnalysisAgent 输出的完整契约（10 个字段）—— 用于补全不完整的
# 响应，使下游的 ``analysis["field"]`` 读取永远不会 KeyError。
FALLBACK: Dict[str, Any] = {
    "is_sql_translatable": False,
    "query_analysis": "",
    "explanation": "Failed to parse response",
    "sql_query": "",
    "tables_used": [],
    "missing_information": [],
    "ambiguities": [],
    "table_descriptions": [],
    "column_descriptions": [],
    "instructions_comments": [],
    "confidence": 0.0,
}


def non_reasoning_completion_options(
    model_name: str, *, enabled: bool = True
) -> Dict[str, Any]:
    """为支持开关的混合思考模型构造轻量任务选项。

    ``enable_thinking`` 是 Qwen3 在 OpenAI-compatible 请求体中的扩展字段，
    不能无条件发送给所有兼容端点。这里依据远端实际接收的模型 ID 做最小的
    能力判断，使用户仍只需要配置 Key、Base URL 和模型名称。
    """
    endpoint_model_id = (model_name or "").strip().lower().rsplit("/", 1)[-1]
    if enabled and endpoint_model_id.startswith("qwen3"):
        return {"extra_body": {"enable_thinking": False}}
    return {}


def is_retryable_model_error(error: BaseException) -> bool:  # pylint: disable=too-many-return-statements
    """判断模型异常是否适合应用层重试。

    超时、限流、服务端错误以及没有明确状态码的通用服务错误通常是
    瞬态故障；鉴权和额度错误是确定性故障，重试只会增加延迟。保留
    ``retryable`` 属性优先级，便于未来的 provider 适配器表达更细的契约。
    """
    if isinstance(error, ModelTimeoutError):
        return True
    if not isinstance(error, ModelServiceError):
        return False

    explicit = getattr(error, "retryable", None)
    if isinstance(explicit, bool):
        return explicit
    if isinstance(error, (ModelAuthenticationError, ModelQuotaError)):
        return False
    status_code = getattr(error, "status_code", None)
    if status_code in {408, 409, 425, 429}:
        return True
    if isinstance(status_code, int) and status_code >= 500:
        return True
    # classify_model_error 对未识别的 provider 异常返回通用
    # ModelServiceError；在无法判断时按瞬态服务故障处理。
    return status_code is None


def model_retry_budget_seconds(
    request_timeout_seconds: float,
    retry_policy: RetryPolicy | None = None,
    *,
    role: str | None = None,
) -> float:
    """Return the worst-case budget for one model retry cycle.

    The one-argument form remains the legacy 1+3 budget for callers that have
    not opted into role policies.  Supplying ``role`` (or a concrete policy)
    makes stage timeout calculation follow the same retry contract as the
    agent.  The value excludes a small scheduling/parsing reserve, which stage
    wrappers add themselves.
    """
    timeout = max(0.0, float(request_timeout_seconds))
    policy = retry_policy
    if policy is None and role is not None:
        policy = retry_policy_for_role(role)
    policy = policy or LEGACY_RETRY_POLICY
    return (
        policy.total_attempts * timeout
        + sum(policy.backoff_seconds[:policy.max_retries])
    )


async def sleep_for_model_retry(retry_number: int) -> None:
    """按第 ``retry_number`` 次重试执行指数退避。

    单独封装 sleep 便于单元测试 patch，也使 agent 层与通用 completion
    层使用完全相同的 1/2/4 秒序列。
    """
    if retry_number < 1 or retry_number > MODEL_MAX_RETRIES:
        raise ValueError("retry_number must be between 1 and MODEL_MAX_RETRIES")
    await asyncio.sleep(MODEL_RETRY_BACKOFF_SECONDS[retry_number - 1])


def _apply_compatible_structured_output(
    messages: List[Dict[str, str]], kwargs: Dict[str, Any]
) -> tuple[List[Dict[str, str]], Dict[str, Any]]:
    """在兼容性优先模式下把 Pydantic schema 注入提示词。"""
    response_format = kwargs.get("response_format")
    if (
        Config.LLM_STRUCTURED_OUTPUT_MODE != "json_object"
        or response_format is None
    ):
        return messages, kwargs

    updated_kwargs = dict(kwargs)
    updated_kwargs["response_format"] = {"type": "json_object"}
    schema_factory = getattr(response_format, "model_json_schema", None)
    if not callable(schema_factory) or not messages:
        return messages, updated_kwargs

    updated_messages = [dict(message) for message in messages]
    target_index = next(
        (
            index
            for index in range(len(updated_messages) - 1, -1, -1)
            if updated_messages[index].get("role") == "user"
        ),
        len(updated_messages) - 1,
    )
    schema = json.dumps(schema_factory(), ensure_ascii=False, separators=(",", ":"))
    updated_messages[target_index]["content"] += (
        "\n\nReturn one JSON object matching this JSON Schema:\n" + schema
    )
    return updated_messages, updated_kwargs


def _completion_content(result: Any) -> str:
    """Return a text representation for both chat and parsed SDK responses."""
    message = result.choices[0].message
    content = getattr(message, "content", None)
    if content is None:
        # Some native structured-output adapters expose the parsed Pydantic
        # value separately and leave ``content`` empty.
        content = getattr(message, "parsed", None)
    if isinstance(content, str):
        return content
    if hasattr(content, "model_dump_json"):
        return content.model_dump_json()
    if isinstance(content, (dict, list)):
        return json.dumps(content, ensure_ascii=False)
    return str(content or "")


async def run_completion(  # pylint: disable=try-except-raise,too-many-locals
    messages: List[Dict[str, str]],
    custom_model: str = None,
    custom_api_key: str = None,
    *,
    application_retries: bool = True,
    retry_policy: RetryPolicy | None = None,
    **kwargs,
) -> str:
    """运行 LLM 补全，可覆盖使用自定义模型/密钥。

    返回第一个选择的 content 字符串。使用 LiteLLM 原生异步接口，使取消能
    传播到底层 HTTP 请求；同时关闭 SDK 内部重试，避免一个 20 秒的管道阶段
    因供应商重试而实际挂起数分钟。
    """
    messages, kwargs = _apply_compatible_structured_output(messages, kwargs)
    model_name = custom_model if custom_model else Config.LLM_MODEL
    completion_args = {
        "model": openai_compatible_model(model_name),
        "messages": messages,
        "top_p": 1,
        "api_key": custom_api_key or Config.LLM_API_KEY,
        "api_base": Config.LLM_BASE_URL,
        "timeout": Config.LLM_REQUEST_TIMEOUT_SECONDS,
        **kwargs,
    }
    # 即使调用方误传 max_retries，也不能重新开启 LiteLLM 内部重试。
    completion_args["max_retries"] = 0

    request_timeout = completion_args.get(
        "timeout", Config.LLM_REQUEST_TIMEOUT_SECONDS
    )
    hard_timeout = (
        float(request_timeout)
        if isinstance(request_timeout, (int, float))
        else Config.LLM_REQUEST_TIMEOUT_SECONDS
    )
    policy = retry_policy or LEGACY_RETRY_POLICY
    total_attempts = policy.total_attempts if application_retries else 1
    for attempt in range(total_attempts):
        try:
            result = await asyncio.wait_for(
                acompletion(**completion_args),
                timeout=hard_timeout,
            )
            return _completion_content(result)
        except asyncio.CancelledError:
            # CancelledError 必须穿透应用层重试，不能被 broad exception
            # 或 retry loop 转化成普通 provider error。
            raise
        except (TimeoutError, asyncio.TimeoutError) as exc:
            error = ModelTimeoutError()
            if (
                application_retries
                and attempt < total_attempts - 1
                and is_retryable_model_error(error)
            ):
                await sleep_for_retry(policy, attempt + 1)
                continue
            raise error from exc
        except ModelServiceError as exc:
            if (
                application_retries
                and attempt < total_attempts - 1
                and is_retryable_model_error(exc)
            ):
                await sleep_for_retry(policy, attempt + 1)
                continue
            raise
        except Exception as exc:
            error = classify_model_error(exc)
            if (
                application_retries
                and attempt < total_attempts - 1
                and is_retryable_model_error(error)
            ):
                await sleep_for_retry(policy, attempt + 1)
                continue
            raise error from exc

    # The loop either returns or raises. Keep a defensive branch for static
    # analysers and unexpected changes to the attempt policy.
    raise ModelServiceError()


class BaseAgent:  # pylint: disable=too-few-public-methods
    """Agent 的基类。"""

    def __init__(self, queries_history: list, result_history: list,
                 custom_api_key: str = None, custom_model: str = None):
        """用查询和结果历史初始化agent。"""
        if result_history is None:
            self.messages = []
        else:
            self.messages = []
            for query, result in zip(queries_history[:-1], result_history):
                self.messages.append({"role": "user", "content": query})
                self.messages.append({"role": "assistant", "content": result})

        self.custom_api_key = custom_api_key
        self.custom_model = custom_model


class ResponseParseError(ValueError):
    """模型响应不符合指定 JSON 契约。"""


def parse_json_object_result(
    response: str,
    *,
    required_keys: tuple[str, ...] = (),
    fallback: Dict[str, Any] | None = None,
    strict: bool = False,
) -> tuple[Dict[str, Any], bool]:
    """提取 JSON 对象，并显式返回 ``(对象, 是否通过格式检查)``。

    ``JSONDecoder.raw_decode`` 能正确处理 JSON 字符串中的花括号，
    而基于花括号计数的解析器无法做到。兼容模式保留原有的 fenced JSON
    容忍行为；严格模式要求整个响应就是一个对象，供需要触发重试的
    Relevancy/Analysis 契约使用。
    """
    decoder = json.JSONDecoder()
    candidates: List[Dict[str, Any]] = []
    body = response or ""

    if strict:
        try:
            whole = json.loads(body.strip())
        except (json.JSONDecodeError, ValueError, TypeError):
            return dict(fallback or {}), False
        if not isinstance(whole, dict):
            return dict(fallback or {}), False
        if not all(key in whole for key in required_keys):
            return dict(fallback or {}), False
        merged = dict(fallback or {})
        merged.update(whole)
        return merged, True

    # 完整的 JSON 响应如果顶层不是对象，就违反所有 agent 的契约；
    # 不要仅仅因为它嵌套在内部就接受一个对象。
    try:
        whole = json.loads(body.strip())
    except (json.JSONDecodeError, ValueError, TypeError):
        whole = None
    if whole is not None and not isinstance(whole, dict):
        return dict(fallback or {}), False
    for index, char in enumerate(body):
        if char != "{":
            continue
        try:
            candidate, _ = decoder.raw_decode(body[index:])
        except (json.JSONDecodeError, ValueError, TypeError):
            continue
        if isinstance(candidate, dict) and all(key in candidate for key in required_keys):
            candidates.append(candidate)

    merged = dict(fallback or {})
    if candidates:
        merged.update(candidates[-1])
    return merged, bool(candidates)


def parse_json_object(
    response: str,
    *,
    required_keys: tuple[str, ...] = (),
    fallback: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    """提取满足调用方特定契约的最后一个 JSON 对象。

    这是向后兼容的宽松解析 API。新代码若需要在格式错误时重试，应使用
    :func:`parse_json_object_result` 的 ``strict=True``，而不能依靠 fallback
    猜测模型是否成功。
    """
    result, _success = parse_json_object_result(
        response, required_keys=required_keys, strict=False,
    )
    merged = dict(fallback or {})
    merged.update(result)
    return merged


def parse_json_object_strict(
    response: str,
    *,
    required_keys: tuple[str, ...] = (),
) -> Dict[str, Any]:
    """严格解析单一 JSON 对象，失败时抛出 :class:`ResponseParseError`。"""
    result, success = parse_json_object_result(
        response, required_keys=required_keys, strict=True,
    )
    if not success:
        raise ResponseParseError(
            "Model response is not a complete JSON object matching the contract"
        )
    return result


def parse_response_result(
    response: str,
    *,
    strict: bool = False,
) -> tuple[Dict[str, Any], bool]:
    """Analysis 契约的解析结果及成功标记。"""
    result, success = parse_json_object_result(
        response,
        required_keys=tuple(FALLBACK) if strict else ("is_sql_translatable", "sql_query"),
        fallback=None if strict else FALLBACK,
        strict=strict,
    )
    return result, success


def parse_response_strict(response: str) -> Dict[str, Any]:
    """严格解析完整 Analysis 契约，失败时抛出格式异常。"""
    result, success = parse_response_result(response, strict=True)
    if not success:
        raise ResponseParseError(
            "Analysis response is not a complete JSON object matching the contract"
        )
    return result


def parse_response(response: str) -> Dict[str, Any]:
    """解析带完整安全默认值的 AnalysisAgent 契约。"""
    return parse_json_object(
        response,
        required_keys=("is_sql_translatable", "sql_query"),
        fallback=FALLBACK,
    )
