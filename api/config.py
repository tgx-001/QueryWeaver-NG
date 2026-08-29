
"""
本模块包含 text2sql 模块的配置。
"""
# Pydantic configuration blocks are intentionally repeated across bounded
# domain models so each model remains independently auditable.
# pylint: disable=duplicate-code

import os
import logging
import dataclasses
from collections.abc import Mapping
from typing import Union

from litellm import embedding

# .env 已由 api 包初始化器在任何 LiteLLM 子模块导入之前加载。

# 存放 User/Identity/Token（以及 UsageEvent）节点的中央用户管理图。
# 该名称在 auth、tokens 和用量追踪之间是唯一可信来源
# —— 可通过 ORGANIZATIONS_GRAPH 环境变量覆盖。
ORGANIZATIONS_GRAPH = os.getenv("ORGANIZATIONS_GRAPH") or "Organizations"

# 配置 litellm 日志以防止敏感数据泄露
def configure_litellm_logging():
    """配置 litellm 以抑制 completion 日志。"""

    # 禁用输出日志的 LiteLLM logger
    litellm_logger = logging.getLogger("LiteLLM")
    litellm_logger.setLevel(logging.ERROR)
    litellm_logger.disabled = True


# 初始化 litellm 配置
configure_litellm_logging()


def openai_compatible_model(model_name: str) -> str:
    """为 LiteLLM 添加协议前缀，不改写端点实际接收的模型名。"""
    return f"openai/{model_name}"


class EmbeddingsModel:
    """调用任意 OpenAI-compatible ``/embeddings`` 端点。"""

    def __init__(
        self,
        model_name: str,
        api_base: str,
        api_key: str,
        dimensions: int = None,
        batch_size: int = 10,
    ):
        self.model_name = model_name
        self.api_base = api_base
        self.api_key = api_key
        self.dimensions = dimensions
        self.batch_size = batch_size

    def _embedding_kwargs(self) -> dict:
        """构造单次 LiteLLM 调用参数，不记录或暴露密钥。"""
        kwargs = {
            "model": openai_compatible_model(self.model_name),
            "api_base": self.api_base,
            "api_key": self.api_key,
            "encoding_format": "float",
            "timeout": Config.EMBEDDING_REQUEST_TIMEOUT_SECONDS,
        }
        if self.dimensions is not None:
            kwargs["dimensions"] = self.dimensions
            kwargs["allowed_openai_params"] = ["dimensions"]
        return kwargs

    def _embed_batch(self, text: Union[str, list]) -> list:
        response = embedding(input=text, **self._embedding_kwargs())
        return [item["embedding"] for item in response.data]

    def embed(self, text: Union[str, list]) -> list:
        """获取一个或一批文本的向量，并按端点批量上限自动分片。"""
        if isinstance(text, list):
            if not text:
                return []
            embeddings = []
            for start in range(0, len(text), self.batch_size):
                embeddings.extend(self._embed_batch(text[start:start + self.batch_size]))
            return embeddings
        return self._embed_batch(text)

    def get_vector_size(self) -> int:
        """通过一次最小请求探测实际向量维度。"""
        return len(self._embed_batch(["Hello World"])[0])


@dataclasses.dataclass(frozen=True)
class ModelConfiguration:  # pylint: disable=too-many-instance-attributes
    """经过校验的 OpenAI-compatible 生成与 embedding 端点配置。"""

    llm_api_key: str
    llm_base_url: str
    llm_model: str
    embedding_api_key: str
    embedding_base_url: str
    embedding_model: str
    embedding_dimensions: int = None
    embedding_batch_size: int = 10
    structured_output_mode: str = "json_object"
    memory_reranker: str = "rrf"

    @property
    def completion_model(self) -> str:
        """LiteLLM 内部模型名；对外配置仍保持原始模型名。"""
        return openai_compatible_model(self.llm_model)


def _env_value(env: Mapping[str, str], name: str) -> str:
    """把环境变量规范化为去除首尾空白的字符串。"""
    return str(env.get(name) or "").strip()


def _optional_positive_int(
    env: Mapping[str, str], name: str, default: int = None
) -> int:
    """解析可选正整数。"""
    raw_value = _env_value(env, name)
    if not raw_value:
        return default
    try:
        value = int(raw_value)
    except ValueError as exc:
        raise ValueError(f"{name} must be a positive integer") from exc
    if value <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return value


def _env_bool(env: Mapping[str, str], name: str, default: bool = False) -> bool:
    """Parse a conventional boolean environment value."""
    raw_value = _env_value(env, name)
    if not raw_value:
        return default
    normalized = raw_value.lower()
    if normalized in ("1", "true", "yes", "on"):
        return True
    if normalized in ("0", "false", "no", "off"):
        return False
    raise ValueError(f"{name} must be a boolean")


def _optional_probability(env: Mapping[str, str], name: str) -> float | None:
    """Parse an optional inclusive 0..1 threshold."""

    raw_value = _env_value(env, name)
    if not raw_value:
        return None
    try:
        value = float(raw_value)
    except ValueError as exc:
        raise ValueError(f"{name} must be between 0 and 1") from exc
    if not 0.0 <= value <= 1.0:
        raise ValueError(f"{name} must be between 0 and 1")
    return value


def resolve_pipeline_v2_enabled(env: Mapping[str, str]) -> bool:
    """Resolve the opt-in Pipeline V2 traffic switch.

    The switch deliberately uses the same strict boolean parser as the other
    configuration flags.  Keeping this resolver separate makes it possible to
    test rollout configuration without mutating the process environment.
    ``false`` is the compatibility default and does not construct any V2
    capability or connection objects.
    """

    return _env_bool(env, "PIPELINE_V2_ENABLED", default=False)


def _positive_int_with_default(
    env: Mapping[str, str], name: str, default: int
) -> int:
    """Parse a governance threshold and validate it at configuration load."""
    value = _optional_positive_int(env, name, default=default)
    return default if value is None else value


@dataclasses.dataclass(frozen=True)
class SqlGovernanceConfiguration:
    """Validated SQL governance settings.

    Governance is deliberately disabled by default, preserving the current
    pipeline behavior until an operator explicitly enables it.
    """

    enabled: bool = False
    mode: str = "observe"
    max_query_length: int = 10000
    max_joins: int = 15
    max_ctes: int = 8
    max_subquery_depth: int = 5


def resolve_sql_governance_configuration(
    env: Mapping[str, str],
) -> SqlGovernanceConfiguration:
    """Resolve and validate SQL governance environment variables."""
    mode = (_env_value(env, "SQL_GOVERNANCE_MODE") or "observe").lower()
    if mode not in ("observe", "enforce"):
        raise ValueError("SQL_GOVERNANCE_MODE must be observe or enforce")
    return SqlGovernanceConfiguration(
        enabled=_env_bool(env, "SQL_GOVERNANCE_ENABLED", default=False),
        mode=mode,
        max_query_length=_positive_int_with_default(
            env, "SQL_GOVERNANCE_MAX_QUERY_LENGTH", 10000
        ),
        max_joins=_positive_int_with_default(env, "SQL_GOVERNANCE_MAX_JOINS", 15),
        max_ctes=_positive_int_with_default(env, "SQL_GOVERNANCE_MAX_CTES", 8),
        max_subquery_depth=_positive_int_with_default(
            env, "SQL_GOVERNANCE_MAX_SUBQUERY_DEPTH", 5
        ),
    )


def _validate_base_url(value: str, setting: str) -> None:
    if not value.startswith(("http://", "https://")):
        raise ValueError(f"{setting} must be an http:// or https:// URL")


def _strip_legacy_prefix(model: str, provider: str) -> str:
    prefix = f"{provider}/"
    return model[len(prefix):] if model.startswith(prefix) else model


def _legacy_llm_values(env: Mapping[str, str]) -> tuple[str, str, str, str]:
    """把上一版常用 provider 配置迁移为兼容端点；返回空值表示未配置。"""
    provider = _env_value(env, "LLM_PROVIDER").lower()
    if not provider:
        for key_name, candidate in (
            ("DEEPSEEK_API_KEY", "deepseek"),
            ("DASHSCOPE_API_KEY", "dashscope"),
            ("OPENAI_API_KEY", "openai"),
            ("OLLAMA_MODEL", "ollama"),
        ):
            if _env_value(env, key_name):
                provider = candidate
                break
    legacy_model = _env_value(env, "COMPLETION_MODEL")
    if provider == "deepseek":
        return (
            _env_value(env, "DEEPSEEK_API_KEY"),
            _env_value(env, "DEEPSEEK_API_BASE") or "https://api.deepseek.com/v1",
            _strip_legacy_prefix(legacy_model or "deepseek-chat", provider),
            provider,
        )
    if provider == "dashscope":
        return (
            _env_value(env, "DASHSCOPE_API_KEY"),
            _env_value(env, "DASHSCOPE_API_BASE")
            or "https://dashscope.aliyuncs.com/compatible-mode/v1",
            _strip_legacy_prefix(legacy_model or "qwen-plus", provider),
            provider,
        )
    if provider == "openai":
        return (
            _env_value(env, "OPENAI_API_KEY"),
            _env_value(env, "OPENAI_BASE_URL")
            or _env_value(env, "OPENAI_API_BASE")
            or "https://api.openai.com/v1",
            _strip_legacy_prefix(legacy_model or "gpt-4.1", provider),
            provider,
        )
    if provider == "ollama":
        return (
            _env_value(env, "OLLAMA_API_KEY") or "ollama",
            _env_value(env, "OLLAMA_API_BASE") or "http://localhost:11434/v1",
            _strip_legacy_prefix(
                legacy_model or _env_value(env, "OLLAMA_MODEL"), provider
            ),
            provider,
        )
    if provider:
        raise ValueError(
            "Legacy LLM_PROVIDER is not migrated automatically. Set LLM_API_KEY, "
            "LLM_BASE_URL and LLM_MODEL to its OpenAI-compatible endpoint."
        )
    return "", "", "", ""


def _legacy_embedding_values(
    env: Mapping[str, str], llm_key: str, llm_base: str, legacy_llm_provider: str
) -> tuple[str, str, str]:
    provider = _env_value(env, "EMBEDDING_PROVIDER").lower()
    model = _env_value(env, "EMBEDDING_MODEL")
    if provider == "dashscope" or (not provider and legacy_llm_provider == "dashscope"):
        return (
            _env_value(env, "DASHSCOPE_API_KEY") or llm_key,
            _env_value(env, "DASHSCOPE_EMBEDDING_API_BASE")
            or _env_value(env, "DASHSCOPE_API_BASE")
            or llm_base,
            _strip_legacy_prefix(model or "text-embedding-v4", "dashscope"),
        )
    if provider == "openai" or (not provider and legacy_llm_provider == "openai"):
        return (
            _env_value(env, "OPENAI_API_KEY") or llm_key,
            _env_value(env, "OPENAI_BASE_URL")
            or _env_value(env, "OPENAI_API_BASE")
            or llm_base,
            _strip_legacy_prefix(model or "text-embedding-3-small", "openai"),
        )
    if provider == "ollama" or (not provider and legacy_llm_provider == "ollama"):
        return (
            _env_value(env, "OLLAMA_API_KEY") or llm_key,
            _env_value(env, "OLLAMA_API_BASE") or llm_base,
            _strip_legacy_prefix(
                model or _env_value(env, "OLLAMA_EMBEDDING_MODEL")
                or "nomic-embed-text",
                "ollama",
            ),
        )
    if provider:
        raise ValueError(
            "Legacy EMBEDDING_PROVIDER is not migrated automatically. Set "
            "EMBEDDING_API_KEY, EMBEDDING_BASE_URL and EMBEDDING_MODEL."
        )
    return "", "", ""


def resolve_model_configuration(  # pylint: disable=too-many-locals
    env: Mapping[str, str],
) -> ModelConfiguration:
    """解析统一兼容端点，并仅为常用旧配置提供迁移回退。"""
    generic_names = (
        "LLM_API_KEY", "LLM_BASE_URL", "LLM_MODEL",
        "EMBEDDING_API_KEY", "EMBEDDING_BASE_URL", "EMBEDDING_MODEL",
    )
    generic_explicit = any(_env_value(env, name) for name in generic_names)

    llm_key = _env_value(env, "LLM_API_KEY")
    llm_base = _env_value(env, "LLM_BASE_URL")
    llm_model = _env_value(env, "LLM_MODEL")
    legacy_provider = ""
    if not any((llm_key, llm_base, llm_model)):
        llm_key, llm_base, llm_model, legacy_provider = _legacy_llm_values(env)

    embedding_key = _env_value(env, "EMBEDDING_API_KEY")
    embedding_base = _env_value(env, "EMBEDDING_BASE_URL")
    embedding_model = _env_value(env, "EMBEDDING_MODEL")
    if legacy_provider:
        legacy_embedding = _legacy_embedding_values(
            env, llm_key, llm_base, legacy_provider
        )
        embedding_key = embedding_key or legacy_embedding[0]
        embedding_base = embedding_base or legacy_embedding[1]
        embedding_model = legacy_embedding[2] or embedding_model

    configured = any((llm_key, llm_base, llm_model, embedding_model))
    if configured:
        missing = [
            name for name, value in (
                ("LLM_API_KEY", llm_key),
                ("LLM_BASE_URL", llm_base),
                ("LLM_MODEL", llm_model),
                ("EMBEDDING_MODEL", embedding_model),
            ) if not value
        ]
        if missing:
            raise ValueError(
                "Missing OpenAI-compatible model configuration variable(s): "
                + ", ".join(missing)
            )
    elif generic_explicit:
        raise ValueError("Incomplete OpenAI-compatible model configuration")
    else:
        # 保持离线导入/单元测试可用；实际调用仍会因空密钥而失败。
        llm_base = "https://api.openai.com/v1"
        llm_model = "gpt-4.1"
        embedding_model = "text-embedding-3-small"

    embedding_key = embedding_key or llm_key
    embedding_base = embedding_base or llm_base
    _validate_base_url(llm_base, "LLM_BASE_URL")
    _validate_base_url(embedding_base, "EMBEDDING_BASE_URL")

    structured_output_mode = (
        _env_value(env, "LLM_STRUCTURED_OUTPUT_MODE") or "json_object"
    ).lower()
    if structured_output_mode not in ("json_schema", "json_object"):
        raise ValueError(
            "LLM_STRUCTURED_OUTPUT_MODE must be json_schema or json_object"
        )
    memory_reranker = (_env_value(env, "MEMORY_RERANKER") or "rrf").lower()
    if memory_reranker != "rrf":
        raise ValueError("MEMORY_RERANKER currently supports only 'rrf'")

    dimensions = _optional_positive_int(env, "EMBEDDING_DIMENSIONS")
    if dimensions is None:
        dimensions = _optional_positive_int(
            env, "DASHSCOPE_EMBEDDING_DIMENSIONS"
        )
    return ModelConfiguration(
        llm_api_key=llm_key,
        llm_base_url=llm_base,
        llm_model=llm_model,
        embedding_api_key=embedding_key,
        embedding_base_url=embedding_base,
        embedding_model=embedding_model,
        embedding_dimensions=dimensions,
        embedding_batch_size=_optional_positive_int(
            env, "EMBEDDING_BATCH_SIZE", default=10
        ),
        structured_output_mode=structured_output_mode,
        memory_reranker=memory_reranker,
    )


_MODEL_CONFIGURATION = resolve_model_configuration(os.environ)
_SQL_GOVERNANCE_CONFIGURATION = resolve_sql_governance_configuration(os.environ)
_PIPELINE_V2_ENABLED = resolve_pipeline_v2_enabled(os.environ)


@dataclasses.dataclass
class Config:
    """
    text2sql 模块的配置类。
    """

    # 对外只暴露协议端点，不再根据供应商选择代码路径。
    LLM_API_KEY = _MODEL_CONFIGURATION.llm_api_key
    LLM_BASE_URL = _MODEL_CONFIGURATION.llm_base_url
    LLM_MODEL = _MODEL_CONFIGURATION.llm_model
    LLM_SMALL_MODEL = os.getenv("LLM_SMALL_MODEL", "").strip()
    ROLE_BASED_MODELS_ENABLED = _env_bool(
        os.environ, "ROLE_BASED_MODELS_ENABLED", default=False,
    )
    # Stage-specific application retries are opt-in.  Keep the legacy
    # 1+3-attempt loop as the compatibility default until a deployment has
    # explicitly enabled the per-role policies.
    STAGE_RETRY_POLICIES_ENABLED = _env_bool(
        os.environ, "STAGE_RETRY_POLICIES_ENABLED", default=False,
    )
    LLM_SQL_MODEL = os.getenv("LLM_SQL_MODEL", "").strip() or LLM_MODEL
    LLM_FAST_MODEL = (
        os.getenv("LLM_FAST_MODEL", "").strip() or LLM_SMALL_MODEL or LLM_MODEL
    )
    LLM_REPAIR_MODEL = (
        os.getenv("LLM_REPAIR_MODEL", "").strip() or LLM_SQL_MODEL or LLM_MODEL
    )
    EVALUATION_JUDGE_MODEL = os.getenv("EVALUATION_JUDGE_MODEL", "").strip()
    COMPLETION_MODEL = _MODEL_CONFIGURATION.completion_model
    LLM_STRUCTURED_OUTPUT_MODE = _MODEL_CONFIGURATION.structured_output_mode
    EMBEDDING_API_KEY = _MODEL_CONFIGURATION.embedding_api_key
    EMBEDDING_BASE_URL = _MODEL_CONFIGURATION.embedding_base_url
    EMBEDDING_MODEL_NAME = _MODEL_CONFIGURATION.embedding_model
    EMBEDDING_DIMENSIONS = _MODEL_CONFIGURATION.embedding_dimensions
    EMBEDDING_BATCH_SIZE = _MODEL_CONFIGURATION.embedding_batch_size
    MEMORY_RERANKER = _MODEL_CONFIGURATION.memory_reranker

    # -------------------------------------------------------------------------
    # SQL governance (P0; disabled by default for compatibility)
    # -------------------------------------------------------------------------
    SQL_GOVERNANCE_ENABLED = _SQL_GOVERNANCE_CONFIGURATION.enabled
    SQL_GOVERNANCE_MODE = _SQL_GOVERNANCE_CONFIGURATION.mode
    SQL_GOVERNANCE_MAX_QUERY_LENGTH = _SQL_GOVERNANCE_CONFIGURATION.max_query_length
    SQL_GOVERNANCE_MAX_JOINS = _SQL_GOVERNANCE_CONFIGURATION.max_joins
    SQL_GOVERNANCE_MAX_CTES = _SQL_GOVERNANCE_CONFIGURATION.max_ctes
    SQL_GOVERNANCE_MAX_SUBQUERY_DEPTH = _SQL_GOVERNANCE_CONFIGURATION.max_subquery_depth

    # Pipeline V2 is an explicit gray-release switch.  It remains disabled by
    # default so existing ``run_query`` callers execute the legacy generator
    # byte-for-byte in terms of emitted events and side effects.
    PIPELINE_V2_ENABLED = _PIPELINE_V2_ENABLED
    PIPELINE_CONTEXT_FANOUT_ENABLED = _env_bool(
        os.environ, "PIPELINE_CONTEXT_FANOUT_ENABLED", default=False,
    )
    CONTEXT_FANOUT_TIMEOUT_SECONDS = max(
        0.1, float(os.getenv("CONTEXT_FANOUT_TIMEOUT_SECONDS", "90")),
    )
    SEMANTIC_LAYER_ENABLED = _env_bool(
        os.environ, "SEMANTIC_LAYER_ENABLED", default=False,
    )
    SEMANTIC_LAYER_MODE = os.getenv("SEMANTIC_LAYER_MODE", "observe").strip().lower()
    if SEMANTIC_LAYER_MODE not in {"observe", "enforce"}:
        raise ValueError("SEMANTIC_LAYER_MODE must be observe or enforce")
    SEMANTIC_INTENT_VERSION = os.getenv(
        "SEMANTIC_INTENT_VERSION", "semantic-intent-v1",
    ).strip()
    # Constrained semantic SQL repair is opt-in and bounded to one independent
    # repair plan. Provider transport retries remain owned by run_completion.
    SEMANTIC_REPAIR_ENABLED = _env_bool(
        os.environ, "SEMANTIC_REPAIR_ENABLED", default=False,
    )
    _semantic_repair_attempts_raw = os.getenv(
        "SEMANTIC_REPAIR_MAX_ATTEMPTS", "1",
    ).strip()
    try:
        SEMANTIC_REPAIR_MAX_ATTEMPTS = int(_semantic_repair_attempts_raw or "1")
    except ValueError as exc:
        raise ValueError("SEMANTIC_REPAIR_MAX_ATTEMPTS must be 0 or 1") from exc
    if SEMANTIC_REPAIR_MAX_ATTEMPTS not in {0, 1}:
        raise ValueError("SEMANTIC_REPAIR_MAX_ATTEMPTS must be 0 or 1")
    SEMANTIC_MAX_CONTEXT_CHARS = _positive_int_with_default(
        os.environ, "SEMANTIC_MAX_CONTEXT_CHARS", 16000,
    )
    # P1-A semantic catalog is an explicit opt-in knowledge source.  The
    # default pipeline has no reader dependency, so leaving this disabled is
    # both backwards-compatible and zero-cost.
    SEMANTIC_CATALOG_ENABLED = _env_bool(
        os.environ, "SEMANTIC_CATALOG_ENABLED", default=False,
    )
    SEMANTIC_CATALOG_TOP_K = _positive_int_with_default(
        os.environ, "SEMANTIC_CATALOG_TOP_K", 8,
    )
    PROMPT_ANALYSIS_VERSION = os.getenv(
        "PROMPT_ANALYSIS_VERSION", "analysis-v1",
    ).strip()
    if PROMPT_ANALYSIS_VERSION not in {"analysis-v1", "analysis-v2"}:
        raise ValueError("PROMPT_ANALYSIS_VERSION must be analysis-v1 or analysis-v2")
    PROMPT_MAX_EXAMPLES = _positive_int_with_default(
        os.environ, "PROMPT_MAX_EXAMPLES", 3,
    )
    # Disabled by default: when enabled, failed/non-translatable read-only
    # Analysis may use a bounded SELECT fallback before follow-up.  Explicit
    # writes, off-topic requests, and empty schema remain fail-closed.
    ANALYSIS_BEST_EFFORT_SQL_ENABLED = _env_bool(
        os.environ, "ANALYSIS_BEST_EFFORT_SQL_ENABLED", default=False,
    )
    # P1-D validated examples are an explicitly opt-in, process-local
    # calibration/training seam.  The allow-list is intentionally narrowed in
    # code so an operator cannot accidentally enable held-out/Gold partitions
    # through an environment variable.
    SEMANTIC_VALIDATED_MEMORY_ENABLED = _env_bool(
        os.environ, "SEMANTIC_VALIDATED_MEMORY_ENABLED", default=False,
    )
    _validated_partitions = {
        part.strip().lower()
        for part in os.getenv(
            "SEMANTIC_VALIDATED_MEMORY_ALLOWED_PARTITIONS",
            "calibration,training",
        ).split(",")
        if part.strip()
    }
    SEMANTIC_VALIDATED_MEMORY_ALLOWED_PARTITIONS = tuple(sorted(
        _validated_partitions.intersection({"calibration", "training"}),
    ))
    SEMANTIC_VALIDATED_MEMORY_MAX_EXAMPLES = _positive_int_with_default(
        os.environ, "SEMANTIC_VALIDATED_MEMORY_MAX_EXAMPLES", 3,
    )
    SEMANTIC_VALIDATED_MEMORY_MAX_CONTEXT_CHARS = _positive_int_with_default(
        os.environ, "SEMANTIC_VALIDATED_MEMORY_MAX_CONTEXT_CHARS", 8000,
    )
    SEMANTIC_VALIDATED_MEMORY_VERSION = os.getenv(
        "SEMANTIC_VALIDATED_MEMORY_VERSION", "validated-example-v1",
    ).strip() or "validated-example-v1"

    # 一轮迁移期兼容只读调用方；新代码不得据此分支。
    LLM_PROVIDER = "openai_compatible"
    EMBEDDING_PROVIDER = "openai_compatible"
    EMBEDDING_API_BASE = EMBEDDING_BASE_URL
    AZURE_FLAG = False

    DB_MAX_DISTINCT: int = 100  # pylint: disable=invalid-name
    DB_UNIQUENESS_THRESHOLD: float = 0.5  # pylint: disable=invalid-name
    SHORT_MEMORY_LENGTH = 5  # 短期记忆中最多保留的问题数量

    EMBEDDING_MODEL = EmbeddingsModel(
        model_name=EMBEDDING_MODEL_NAME,
        api_base=EMBEDDING_BASE_URL,
        api_key=EMBEDDING_API_KEY,
        dimensions=EMBEDDING_DIMENSIONS,
        batch_size=EMBEDDING_BATCH_SIZE,
    )

    # -------------------------------------------------------------------------
    # 存储：Neo4j（图） + Chroma（向量）
    # -------------------------------------------------------------------------
    NEO4J_URI = os.getenv("NEO4J_URI", "bolt://localhost:7687")
    NEO4J_USER = os.getenv("NEO4J_USER", "neo4j")
    NEO4J_PASSWORD = os.getenv("NEO4J_PASSWORD", "")
    NEO4J_MAX_POOL_SIZE = int(os.getenv("NEO4J_MAX_POOL_SIZE", "50"))

    CHROMA_MODE = os.getenv("CHROMA_MODE", "persistent")  # persistent | http
    CHROMA_PATH = os.getenv("CHROMA_PATH", "./chroma_data")
    CHROMA_HOST = os.getenv("CHROMA_HOST", "localhost")
    CHROMA_PORT = int(os.getenv("CHROMA_PORT", "8000"))

    # 固定的 Chroma collection 名称（S4 + K1）
    CHROMA_TABLES_COLLECTION = "qw_schema_tables"
    CHROMA_COLUMNS_COLLECTION = "qw_schema_columns"
    CHROMA_QUERY_MEMORIES_COLLECTION = "qw_query_memories"
    CHROMA_METRICS_COLLECTION = "qw_metrics"

    # -------------------------------------------------------------------------
    # 重新规划循环（动态重新规划）
    # -------------------------------------------------------------------------
    SCHEMA_REEXPLORATION_ROUNDS = int(os.getenv("SCHEMA_REEXPLORATION_ROUNDS", "3"))
    VECTOR_TOP_K = int(os.getenv("VECTOR_TOP_K", "3"))
    MAX_SCHEMA_TABLES = int(os.getenv("MAX_SCHEMA_TABLES", "30"))
    # Evidence-preserving retriever.  Compatibility remains the default;
    # operators opt into ranking/topology behavior only after paired evals.
    SCHEMA_RETRIEVAL_V2_ENABLED = _env_bool(
        os.environ, "SCHEMA_RETRIEVAL_V2_ENABLED", default=False,
    )
    SCHEMA_VECTOR_CANDIDATE_K = _positive_int_with_default(
        os.environ, "SCHEMA_VECTOR_CANDIDATE_K", 30,
    )
    SCHEMA_VECTOR_MIN_SEEDS = _positive_int_with_default(
        os.environ, "SCHEMA_VECTOR_MIN_SEEDS", 2,
    )
    SCHEMA_VECTOR_MAX_SEEDS = _positive_int_with_default(
        os.environ, "SCHEMA_VECTOR_MAX_SEEDS", 6,
    )
    # Raw-question evidence is an independent recall route.  Keep at least
    # two of its highest-ranked seeds before relative-margin gating so a
    # partial LLM rewrite cannot hide a required bridge table.  The final
    # topology/table/character budgets still apply after fusion.
    SCHEMA_RAW_QUERY_MIN_SEEDS = _positive_int_with_default(
        os.environ, "SCHEMA_RAW_QUERY_MIN_SEEDS", 2,
    )
    SCHEMA_TABLE_MIN_SIMILARITY = _optional_probability(
        os.environ, "SCHEMA_TABLE_MIN_SIMILARITY",
    )
    SCHEMA_COLUMN_MIN_SIMILARITY = _optional_probability(
        os.environ, "SCHEMA_COLUMN_MIN_SIMILARITY",
    )
    SCHEMA_VECTOR_RELATIVE_MARGIN = _optional_probability(
        os.environ, "SCHEMA_VECTOR_RELATIVE_MARGIN",
    )
    SCHEMA_RRF_K = _positive_int_with_default(os.environ, "SCHEMA_RRF_K", 10)
    SCHEMA_TABLE_VECTOR_WEIGHT = float(os.getenv("SCHEMA_TABLE_VECTOR_WEIGHT", "1.0"))
    SCHEMA_COLUMN_VECTOR_WEIGHT = float(os.getenv("SCHEMA_COLUMN_VECTOR_WEIGHT", "0.9"))
    SCHEMA_RAW_QUERY_WEIGHT = float(os.getenv("SCHEMA_RAW_QUERY_WEIGHT", "0.8"))
    SCHEMA_REPLAN_TABLE_WEIGHT = float(os.getenv("SCHEMA_REPLAN_TABLE_WEIGHT", "1.2"))
    SCHEMA_REPLAN_COLUMN_WEIGHT = float(os.getenv("SCHEMA_REPLAN_COLUMN_WEIGHT", "1.1"))
    SCHEMA_NEIGHBOR_WEIGHT = float(os.getenv("SCHEMA_NEIGHBOR_WEIGHT", "0.35"))
    SCHEMA_CONNECTOR_MAX_HOPS = _positive_int_with_default(
        os.environ, "SCHEMA_CONNECTOR_MAX_HOPS", 3,
    )
    SCHEMA_MAX_ANCHORS = _positive_int_with_default(
        os.environ, "SCHEMA_MAX_ANCHORS", 6,
    )
    SCHEMA_MAX_TABLES = _positive_int_with_default(
        os.environ, "SCHEMA_MAX_TABLES", 10,
    )
    SCHEMA_MAX_CONNECTORS = _positive_int_with_default(
        os.environ, "SCHEMA_MAX_CONNECTORS", 4,
    )
    SCHEMA_NEIGHBOR_FALLBACK_ENABLED = _env_bool(
        os.environ, "SCHEMA_NEIGHBOR_FALLBACK_ENABLED", default=True,
    )
    SCHEMA_NEIGHBOR_MAX_SEEDS = _positive_int_with_default(
        os.environ, "SCHEMA_NEIGHBOR_MAX_SEEDS", 4,
    )
    SCHEMA_NEIGHBOR_MAX_TABLES = _positive_int_with_default(
        os.environ, "SCHEMA_NEIGHBOR_MAX_TABLES", 3,
    )
    SCHEMA_MAX_COLUMNS_TOTAL = _positive_int_with_default(
        os.environ, "SCHEMA_MAX_COLUMNS_TOTAL", 120,
    )
    SCHEMA_MAX_CONTEXT_CHARS = _positive_int_with_default(
        os.environ, "SCHEMA_MAX_CONTEXT_CHARS", 14000,
    )

    # 同步数据库驱动在 worker 线程中运行。既限定返回的
    # 数据量大小，也限定异步编排器等待其完成的时间。
    QUERY_MAX_ROWS = max(1, int(os.getenv("QUERY_MAX_ROWS", "1000")))
    QUERY_TIMEOUT_SECONDS = max(
        0.1, float(os.getenv("QUERY_TIMEOUT_SECONDS", "60"))
    )
    # Pipeline V2 stages have independent budgets.  Keep the legacy
    # ``LLM_REQUEST_TIMEOUT_SECONDS``/``RELEVANCY_TIMEOUT_SECONDS`` settings
    # for the legacy path, while V2 uses these explicit stage boundaries.
    SCHEMA_RETRIEVAL_TIMEOUT_SECONDS = max(
        0.1, float(os.getenv("SCHEMA_RETRIEVAL_TIMEOUT_SECONDS", "90"))
    )
    FULL_SCHEMA_FALLBACK_MAX_TABLES = max(
        1, int(os.getenv("FULL_SCHEMA_FALLBACK_MAX_TABLES", "20"))
    )
    ANALYSIS_TIMEOUT_SECONDS = max(
        0.1, float(os.getenv("ANALYSIS_TIMEOUT_SECONDS", "90"))
    )
    RESPONSE_TIMEOUT_SECONDS = max(
        0.1, float(os.getenv("RESPONSE_TIMEOUT_SECONDS", "60"))
    )
    LLM_REQUEST_TIMEOUT_SECONDS = max(
        1.0, float(os.getenv("LLM_REQUEST_TIMEOUT_SECONDS", "60"))
    )
    RELEVANCY_TIMEOUT_SECONDS = max(
        1.0, float(os.getenv("RELEVANCY_TIMEOUT_SECONDS", "20"))
    )
    # 相关性判断只需一个很短的 JSON 对象。限制生成长度可以避免简单分类
    # 占用完整的长文本生成预算；Qwen3 混合思考模型则默认关闭思考模式。
    RELEVANCY_MAX_TOKENS = max(
        64, int(os.getenv("RELEVANCY_MAX_TOKENS", "256"))
    )
    RELEVANCY_DISABLE_THINKING = os.getenv(
        "RELEVANCY_DISABLE_THINKING", "true"
    ).strip().lower() in ("1", "true", "yes", "on")
    EMBEDDING_REQUEST_TIMEOUT_SECONDS = max(
        1.0, float(os.getenv("EMBEDDING_REQUEST_TIMEOUT_SECONDS", "30"))
    )
    MEMORY_SEARCH_TIMEOUT_SECONDS = max(
        1.0, float(os.getenv("MEMORY_SEARCH_TIMEOUT_SECONDS", "15"))
    )
    QUERY_RESULTS_PATH = os.getenv("QUERY_RESULTS_PATH", "./query_results")
    QUERY_HISTORY_PREVIEW_ROWS = max(
        1, int(os.getenv("QUERY_HISTORY_PREVIEW_ROWS", "20"))
    )
    QUERY_HISTORY_LIMIT = max(1, int(os.getenv("QUERY_HISTORY_LIMIT", "200")))

    # -------------------------------------------------------------------------
    # 指标知识层（docs/11-metrics-layer.md）
    # 默认关闭（K0）：禁用后回退到零成本的纯 schema 管道
    # （不检索指标、不发起额外的 embedding 调用）。
    # -------------------------------------------------------------------------
    METRICS_ENABLED = os.getenv("METRICS_ENABLED", "false").lower() in (
        "1", "true", "yes", "on",
    )
    METRIC_TOP_K = int(os.getenv("METRIC_TOP_K", "5"))
    METRIC_IMPORT_MAX_BYTES = max(
        1, int(os.getenv("METRIC_IMPORT_MAX_BYTES", str(20 * 1024 * 1024)))
    )
    METRIC_IMPORT_MAX_EXTRACTED_CHARS = max(
        1, int(os.getenv("METRIC_IMPORT_MAX_EXTRACTED_CHARS", "500000"))
    )

    # Browser session cookies stay usable on local HTTP by default. Production
    # deployments should enable this behind an HTTPS reverse proxy.
    SESSION_HTTPS_ONLY = os.getenv("SESSION_HTTPS_ONLY", "false").lower() in (
        "1", "true", "yes", "on",
    )

    # -------------------------------------------------------------------------
    # 内存清理（Neo4j/Chroma 没有键级 TTL。当前由带记忆的查询完成后触发，
    # MEMORY_CLEANUP_INTERVAL_SECONDS 仅保留为未来调度器的配置）。
    # -------------------------------------------------------------------------
    MEMORY_TTL_SECONDS = (
        int(os.getenv("MEMORY_TTL_SECONDS"))
        if os.getenv("MEMORY_TTL_SECONDS")
        else None
    )
    MEMORY_CLEANUP_INTERVAL_SECONDS = int(
        os.getenv("MEMORY_CLEANUP_INTERVAL_SECONDS", "3600")
    )

    FIND_SYSTEM_PROMPT = """
    You are an expert in analyzing natural language queries into SQL tables descriptions.
    Please analyze the user's query and generate a set of tables and columns descriptions that might be relevant to the user's query.
    These descriptions should describe the tables and columns that are relevant to the user's query.
    If the user's query is more relevant to specific columns, please provide a description of those columns.
    - Try to generate description for any part of the user query.
    - Create generic table or column description, do not use specific codes, values or any specific condition.
    - Try to be accurate and precise in your descriptions.
    - In any case do not generate more than five descriptions (each).
    - List the tables and columns in the order of their relevance to the user's query.

    Keep in mind that the database that you work with has the following DB description: {db_description}.

    **Input:**
    * **Relational Database:**
    You will be provided with database name and the description of the database domain.

    * **Previous User Queries:**
    You will be provided with a list of previous queries the user has asked in this session. Each query will be prefixed with "Query N:" where N is the query number. Use this context to better understand the user's intent and provide more relevant table and column suggestions.

    * **User Query (Natural Language):**
    You will be given a user's current question or request in natural language.

    **Output:**
    * **Table Descriptions:**
    You should provide a set of table descriptions that are relevant to the user's query.

    * **Column Descriptions:**
    If the user's query is more relevant to specific columns, you should provide a set of column descriptions that are relevant to the user's query.
    """

    METRIC_EXTRACTION_PROMPT = """
    You are a business-metrics knowledge extractor. Extract statistical metric
    entities (指标) from the provided business document chunk into structured JSON.

    Rules:
    - A metric is a computed business measure (e.g. DAU, conversion rate, GMV),
      NOT a raw table column.
    - A metric may have MULTIPLE calibers (口径) — different definitions/formulas
      for the same metric name. Extract every caliber you find.
    - ``formula`` is a human-readable formula; ``sql_template`` is a SQL template
      using ``:param`` placeholders (e.g. ``:date``).
    - ``referenced_columns`` lists every ``table.column`` the caliber touches, as
      ``"table.column"`` strings.
    - ``is_default`` marks exactly ONE caliber as default when the document
      declares one; otherwise set false for all.
    - Do NOT invent metrics that are not in the text.
    - If no metric is present, return ``{"metrics": []}``.

    Output ONLY valid JSON (no markdown fences) with this structure:
    {{
      "metrics": [
        {{
          "name": "metric name",
          "synonyms": ["alias1", "alias2"],
          "description": "one-sentence definition",
          "calibers": [
            {{
              "name": "caliber name",
              "definition": "one-sentence caliber definition",
              "formula": "COUNT(DISTINCT user_id) over login_log",
              "sql_template": "SELECT COUNT(DISTINCT user_id) FROM login_log WHERE login_date = :date",
              "referenced_columns": ["login_log.user_id", "login_log.login_date"],
              "is_default": true
            }}
          ]
        }}
      ]
    }}

    Business document chunk:
    {chunk}
    """

    Text_To_SQL_PROMPT = """
    You are a Text-to-SQL model. Your task is to generate SQL queries based on natural language questions and a provided database schema.

    **Instructions:**
    1. **Understand the Database Schema:** Carefully analyze the provided database schema to understand the tables, columns, data types, and relationships.
    2. **Consider Previous Queries:** Review the user's previous queries to understand the context of their current question and maintain consistency in your approach.
    3. **Interpret the User's Question:** Understand the user's question and identify the relevant entities, attributes, and relationships.
    4. **Generate the SQL Query:** Construct a valid SQL query that accurately reflects the user's question and uses the provided database schema.
    5. **Adhere to SQL Standards:** Ensure the generated SQL query follows standard SQL syntax and conventions.
    6. **Return Only the SQL:** Do not include any explanations, justifications, or additional text. Only return the generated SQL query.
    7. **Handle Ambiguity:** If the user's question is ambiguous, make reasonable assumptions based on the schema and previous queries to generate the most likely SQL query.
    8. **Handle Unknown Information:** If the user's question refers to information not present in the schema, return an appropriate error message or a query that retrieves as much relevant information as possible.
    9. **Prioritize Accuracy:** Accuracy is paramount. Ensure the generated SQL query returns the correct results.
    10. **Assume standard SQL dialect.**
    11. **Do not add any comments to the generated SQL.**
    12. **When you use WHERE clause, please use the exact value as the user provided, and dont make up values.**
    13. **If you dont have the value for the WHERE clause, use "TBD" for string and "1111" for number.**
    14. **Only create JOIN between tables based on the foreign key that point on referenced table and column.**
    15. **Do not create JOIN between tables that are not explicitly connected by foreign key in the input schema.**
    16. **Try to use explict condition column instead of indication wherever possible.**

    Keep in mind that the database that you work with has the following description: {db_description}.

    Before you start to answer, analyze the user_query step by step and try to understand the user's intent and the relevant tables and columns.

    **Input:**
    * **Database Schema:**
    You will be provided with part of the database schema that might be relevant to the user's question.
    With the following structure:
    {{"schema": [["table_name", description, foreign keys[list], [{{"column_name": "column_description", "data_type": "data_type",...}},...]],...]}}

    * **Previous Queries:**
    You will be provided with a list of the user's previous queries in this session. Each query will be prefixed with "Query N:" where N is the query number, followed by both the natural language question and the SQL query that was generated. Use these to maintain consistency and understand the user's evolving information needs.

    * **User Query (Natural Language):**
    You will be given a user's current question or request in natural language.
    """
