"""Default dependency assembly for the opt-in Pipeline V2 path.

The factory in this module is intentionally boring: it wires the already
extracted business stages together and keeps all request secrets in closures.
It does not run a model, inspect a graph, or register a connection while the
stage list is being built.  Capability creation happens only inside
``DatabaseContextStage`` and is released by the orchestrator's request
cleanup.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Optional

from api.agents import AnalysisAgent, FollowUpAgent, RelevancyAgent
from api.agents.best_effort_sql import BestEffortSqlGenerator
from api.agents.healer_agent import HealerAgent
from api.agents.utils import model_retry_budget_seconds
from api.capabilities import LoaderCapabilityFactory
from api.capabilities.dialect import DialectRegistry
from api.config import Config
from api.core.pipeline import (
    check_schema_modification,
    format_ai_response,
    is_general_graph,
    resolve_graph_name,
    save_memory_background,
    validate_and_truncate_chat,
)
from api.graph import (
    apply_schema_budget,
    find,
    get_db_description,
    get_user_rules,
    merge_table_results,
    normalize_descriptions,
)
from api.metrics import find_metrics, format_metric_context
from api.memory.validated_memory import (
    InMemoryValidatedExampleStore,
    ValidatedExampleMemory,
)
from api.governance import governance_config_from_config
from api.semantic import SemanticContextBuilder, SemanticChecker, SemanticRepairAgent

from .delivery import DeliveryEventSink
from .stages import (
    AnalysisAndReplanStage,
    ContextFanoutStage,
    DatabaseContextStage,
    MemoryContextStage,
    RelevancyStage,
    ResponseAndPersistenceStage,
    SemanticContextStage,
    SemanticRepairStage,
    SemanticValidationStage,
    SchemaMetricRetrievalStage,
    SqlExecutionAndHealingStage,
    SqlGovernanceStage,
)


@dataclass(frozen=True, slots=True)
class DefaultPipelineSettings:
    """Request-local values used by default stage closures.

    ``custom_api_key`` is deliberately not exposed by ``repr``.  It is only
    captured by closures that invoke the existing Agents and never enters a
    ``QueryInput``, ``PipelineState`` or trace metadata.
    """

    user_id: str
    graph_id: str
    db: Any = None
    custom_api_key: Optional[str] = None
    custom_model: Optional[str] = None
    use_user_rules: bool = True

    def __repr__(self) -> str:
        return (
            "DefaultPipelineSettings("
            f"user_id={self.user_id!r}, graph_id={self.graph_id!r}, "
            f"custom_model={self.custom_model!r})"
        )


_DEFAULT_VALIDATED_MEMORY_STORE: InMemoryValidatedExampleStore | None = None


def _default_validated_memory() -> ValidatedExampleMemory | None:
    """Return the opt-in process-local P1-D adapter.

    This is intentionally an in-memory seam, not a claim that durable
    validated-memory persistence exists.  Production callers may inject a
    ``ValidatedExampleStore`` through ``dependencies`` when they have a
    separately governed backend.
    """

    global _DEFAULT_VALIDATED_MEMORY_STORE  # pylint: disable=global-statement
    if not bool(getattr(Config, "SEMANTIC_VALIDATED_MEMORY_ENABLED", False)):
        return None
    if _DEFAULT_VALIDATED_MEMORY_STORE is None:
        _DEFAULT_VALIDATED_MEMORY_STORE = InMemoryValidatedExampleStore(
            max_examples=getattr(Config, "SEMANTIC_VALIDATED_MEMORY_MAX_EXAMPLES", 3),
            max_context_chars=getattr(
                Config, "SEMANTIC_VALIDATED_MEMORY_MAX_CONTEXT_CHARS", 8000,
            ),
        )
    return ValidatedExampleMemory(
        _DEFAULT_VALIDATED_MEMORY_STORE,
        enabled=True,
        max_examples=getattr(Config, "SEMANTIC_VALIDATED_MEMORY_MAX_EXAMPLES", 3),
        max_context_chars=getattr(
            Config, "SEMANTIC_VALIDATED_MEMORY_MAX_CONTEXT_CHARS", 8000,
        ),
    )


def _dependency(
    name: str,
    defaults: Mapping[str, Any],
    dependencies: Optional[Mapping[str, Any]],
    overrides: Mapping[str, Any],
) -> Any:
    """Return an explicit override before a named dependency/default."""

    if name in overrides:
        return overrides[name]
    if dependencies and name in dependencies:
        return dependencies[name]
    return defaults.get(name)


def _retry_aware_timeout(configured: Optional[float], request_timeout: float) -> float:
    """Keep a stage wrapper from cancelling the application retry loop early."""

    configured_value = max(0.0, float(configured or 0.0))
    # One second covers event-loop scheduling and response parsing after the
    # four request deadlines plus the deterministic 1/2/4 second backoff.
    retry_budget = model_retry_budget_seconds(request_timeout) + 1.0
    return max(configured_value, retry_budget)


def build_default_stages(  # pylint: disable=too-many-locals,too-many-arguments,too-many-statements
    user_id: str,
    graph_id: str,
    *,
    db: Any = None,
    custom_api_key: Optional[str] = None,
    custom_model: Optional[str] = None,
    delivery_sink: Optional[DeliveryEventSink] = None,
    dependencies: Optional[Mapping[str, Any]] = None,
    **overrides: Any,
) -> tuple[Any, ...]:
    """Build the eight real Pipeline V2 business stages in order.

    Tests and controlled rollouts may replace any named dependency through
    ``dependencies`` or keyword overrides.  The returned tuple contains real
    stage instances; no legacy ``run_query`` generator is wrapped as a stage.
    """

    settings = DefaultPipelineSettings(
        user_id=user_id,
        graph_id=graph_id,
        db=db,
        custom_api_key=custom_api_key,
        custom_model=custom_model,
        use_user_rules=True,
    )
    role_models_enabled = bool(getattr(Config, "ROLE_BASED_MODELS_ENABLED", False))
    sql_model = settings.custom_model or (
        getattr(Config, "LLM_SQL_MODEL", Config.LLM_MODEL)
        if role_models_enabled else Config.LLM_MODEL
    )
    fast_model = (
        getattr(Config, "LLM_FAST_MODEL", Config.LLM_MODEL)
        if role_models_enabled else settings.custom_model
    )
    repair_model = (
        getattr(Config, "LLM_REPAIR_MODEL", Config.LLM_MODEL)
        if role_models_enabled else settings.custom_model
    )

    # Functions are kept in this mapping so assembly can be inspected and
    # overridden without executing any of them.
    defaults: dict[str, Any] = {
        "graph_resolver": resolve_graph_name,
        "db_description_loader": get_db_description,
        "user_rules_loader": get_user_rules,
        "capability_factory": LoaderCapabilityFactory(),
        "dialect_registry": DialectRegistry(),
    }
    defaults.update({
        "schema_finder": None,
        "metric_finder": None,
        "metric_formatter": format_metric_context,
        "memory_factory": None,
        "validated_memory": None,
        "relevancy_checker": None,
        "analyzer_factory": None,
        "best_effort_sql_generator": None,
        "followup_generator": None,
        "governance_evaluator": None,
        "healer": None,
        "formatter": None,
        "persistence": None,
        "schema_modifying_checker": None,
        # P1-A is intentionally dependency-injected.  The default assembly
        # does not construct an external Neo4j/Chroma catalog client.
        "semantic_catalog_reader": None,
    })

    graph_resolver = _dependency("graph_resolver", defaults, dependencies, overrides)
    db_description_loader = _dependency(
        "db_description_loader", defaults, dependencies, overrides,
    )
    user_rules_loader = _dependency("user_rules_loader", defaults, dependencies, overrides)
    capability_factory = _dependency("capability_factory", defaults, dependencies, overrides)
    dialect_registry = _dependency("dialect_registry", defaults, dependencies, overrides)

    queries_history, result_history, instructions, use_user_rules = (
        _history_for_assembly(overrides.get("chat_data"), user_id)
    )
    # Explicit history is useful to callers constructing stages outside the
    # facade; the normal facade passes chat_data through this override.
    if "queries_history" in overrides:
        queries_history = list(overrides["queries_history"])
    if "result_history" in overrides:
        result_history = list(overrides["result_history"] or [])
    instructions = overrides.get("instructions", instructions)
    if "use_user_rules" in overrides:
        use_user_rules = bool(overrides["use_user_rules"])
    del instructions  # QueryInput already carries the request instruction.

    async def relevancy_checker(question: str, db_description: str) -> dict[str, Any]:
        agent = RelevancyAgent(
            list(queries_history),
            list(result_history),
            settings.custom_api_key,
            fast_model,
        )
        return await agent.get_answer(question, db_description)

    async def schema_finder(  # pylint: disable=too-many-positional-arguments
        graph_id: str,
        queries_history: list[str],
        db_description: Optional[str] = None,
        descriptions: Optional[dict[str, Any]] = None,
        existing_tables: Optional[list[list[Any]]] = None,
        include_neighbor: bool = False,
        return_evidence: bool = False,
    ) -> Any:
        use_evidence = return_evidence and bool(Config.SCHEMA_RETRIEVAL_V2_ENABLED)
        return await find(
            graph_id,
            list(queries_history),
            db_description=db_description,
            db=settings.db,
            descriptions=descriptions,
            existing_tables=existing_tables,
            include_neighbor=include_neighbor,
            return_evidence=use_evidence,
        )

    async def metric_finder(graph_id: str, query: str) -> list[dict[str, Any]]:
        return await find_metrics(graph_id, query, db=settings.db)

    async def memory_factory(user_id: str, namespaced_graph_id: str) -> Any:
        # Importing the memory tool is intentionally deferred: graphiti is an
        # optional server dependency and disabled memory must stay cheap.
        # pylint: disable=import-outside-toplevel
        from api.core.text2sql import _create_memory_tool

        return await _create_memory_tool(
            user_id, namespaced_graph_id, db=settings.db,
        )

    validated_memory = _dependency(
        "validated_memory", defaults, dependencies, overrides,
    )
    if validated_memory is None and not (
        "validated_memory" in overrides
        or (dependencies and "validated_memory" in dependencies)
    ):
        validated_memory = _default_validated_memory()

    def analyzer_factory(state: Any) -> AnalysisAgent:
        query = state.query_input
        history = list(query.chat_history) + [query.question]
        return AnalysisAgent(
            history,
            list(query.result_history),
            settings.custom_api_key,
            sql_model,
            prompt_version=getattr(Config, "PROMPT_ANALYSIS_VERSION", "analysis-v1"),
            max_examples=getattr(Config, "PROMPT_MAX_EXAMPLES", 3),
        )

    best_effort_sql_generator = _dependency(
        "best_effort_sql_generator", defaults, dependencies, overrides,
    )
    if best_effort_sql_generator is None and getattr(
        Config, "ANALYSIS_BEST_EFFORT_SQL_ENABLED", False,
    ):
        best_effort_sql_generator = BestEffortSqlGenerator(
            custom_api_key=settings.custom_api_key,
            custom_model=sql_model,
        )

    async def followup_generator(
        user_question: str, analysis_result: Mapping[str, Any],
    ) -> str:
        query = list(queries_history) or [user_question]
        agent = FollowUpAgent(
            query,
            list(result_history),
            settings.custom_api_key,
            fast_model,
        )
        return await agent.generate_follow_up_question(user_question, dict(analysis_result))

    async def response_formatter(
        queries_history: list[str],
        result_history: Optional[list[str]],
        sql_query: str,
        query_results: list[Any],
        db_description: str,
    ) -> str:
        return await format_ai_response(
            list(queries_history),
            list(result_history or []),
            sql_query,
            query_results,
            db_description,
            settings.custom_api_key,
            fast_model,
        )

    async def persistence_callback(  # pylint: disable=too-many-positional-arguments
        memory_tool: Any,
        question: str,
        sql_query: str,
        success: bool = True,
        error: str = "",
        full_response: Optional[dict[str, Any]] = None,
        **_: Any,
    ) -> None:
        # ``save_memory_background`` creates tasks and must run in the event
        # loop, hence this adapter is async rather than sent to a worker.
        save_memory_background(
            memory_tool,
            question,
            sql_query,
            success,
            error,
            full_response=full_response,
            chat_histories=[list(queries_history), list(result_history)],
        )

    def schema_modifying_checker(sql: str, state: Any = None) -> tuple[bool, str]:
        bundle = getattr(state, "capability_bundle", None)
        loader_class = getattr(getattr(bundle, "runner", None), "loader_class", None)
        if loader_class is None:
            return False, ""
        try:
            return check_schema_modification(sql, loader_class)
        except Exception:  # pylint: disable=broad-exception-caught
            return False, ""

    dependency_values = {
        "relevancy_checker": relevancy_checker,
        "schema_finder": schema_finder,
        "metric_finder": metric_finder,
        "memory_factory": memory_factory,
        "validated_memory": validated_memory,
        "analyzer_factory": analyzer_factory,
        "followup_generator": followup_generator,
        "formatter": response_formatter,
        "persistence": persistence_callback,
        "schema_modifying_checker": schema_modifying_checker,
    }
    for name in dependency_values:
        if name in overrides or (dependencies and name in dependencies):
            dependency_values[name] = _dependency(name, dependency_values, dependencies, overrides)
    evaluator = _dependency("governance_evaluator", defaults, dependencies, overrides)
    if evaluator is None:
        evaluator = None  # Let the stage use the canonical P0 evaluator.
    healer = _dependency("healer", defaults, dependencies, overrides)
    if healer is None:
        healer = HealerAgent(
            max_healing_attempts=3,
            custom_api_key=settings.custom_api_key,
            custom_model=repair_model,
        )

    policy = _dependency(
        "governance_policy", {}, dependencies, overrides,
    ) or governance_config_from_config(Config)
    metrics_enabled = bool(
        _dependency("metrics_enabled", {"metrics_enabled": Config.METRICS_ENABLED}, dependencies, overrides)
    )
    relevancy_timeout = _retry_aware_timeout(
        getattr(Config, "RELEVANCY_TIMEOUT_SECONDS", 20.0),
        getattr(Config, "RELEVANCY_TIMEOUT_SECONDS", 20.0),
    )
    analysis_timeout = _retry_aware_timeout(
        getattr(Config, "ANALYSIS_TIMEOUT_SECONDS", 90.0),
        getattr(Config, "LLM_REQUEST_TIMEOUT_SECONDS", 60.0),
    )

    database_stage = DatabaseContextStage(
            graph_resolver,
            db_description_loader,
            capability_factory,
            user_rules_loader=user_rules_loader if use_user_rules else None,
            delivery_sink=delivery_sink,
            timeout_seconds=getattr(Config, "QUERY_TIMEOUT_SECONDS", None),
        )
    relevancy_stage = RelevancyStage(
            _dependency("relevancy_checker", dependency_values, dependencies, overrides),
            timeout_seconds=relevancy_timeout,
            delivery_sink=delivery_sink,
        )
    schema_stage = SchemaMetricRetrievalStage(
            _dependency("schema_finder", dependency_values, dependencies, overrides),
            _dependency("metric_finder", dependency_values, dependencies, overrides),
            _dependency("metric_formatter", defaults, dependencies, overrides),
            metrics_enabled=metrics_enabled,
            timeout_seconds=getattr(
                Config, "SCHEMA_RETRIEVAL_TIMEOUT_SECONDS",
                getattr(Config, "QUERY_TIMEOUT_SECONDS", None),
            ),
            delivery_sink=delivery_sink,
            fallback_enabled=getattr(
                Config, "ANALYSIS_BEST_EFFORT_SQL_ENABLED", False,
            ),
        )
    memory_stage = MemoryContextStage(
            _dependency("memory_factory", dependency_values, dependencies, overrides),
            validated_memory=_dependency(
                "validated_memory", dependency_values, dependencies, overrides,
            ),
            timeout_seconds=getattr(Config, "MEMORY_SEARCH_TIMEOUT_SECONDS", None),
            delivery_sink=delivery_sink,
        )
    if getattr(Config, "PIPELINE_CONTEXT_FANOUT_ENABLED", False):
        context_stages = (
            ContextFanoutStage(
                relevancy_stage,
                schema_stage,
                memory_stage,
                timeout_seconds=getattr(Config, "CONTEXT_FANOUT_TIMEOUT_SECONDS", None),
            ),
        )
    else:
        context_stages = (relevancy_stage, schema_stage, memory_stage)
    semantic_enabled = bool(getattr(Config, "SEMANTIC_LAYER_ENABLED", False))
    semantic_mode = getattr(Config, "SEMANTIC_LAYER_MODE", "observe")
    semantic_context_stages = ()
    semantic_validation_stages = ()
    semantic_repair_stages = ()
    if semantic_enabled:
        semantic_catalog_reader = _dependency(
            "semantic_catalog_reader", defaults, dependencies, overrides,
        )
        semantic_catalog_enabled = bool(
            getattr(Config, "SEMANTIC_CATALOG_ENABLED", False)
            and semantic_catalog_reader is not None
        )
        semantic_context_stages = (SemanticContextStage(
            SemanticContextBuilder(
                max_chars=getattr(Config, "SEMANTIC_MAX_CONTEXT_CHARS", 16000),
                catalog_reader=semantic_catalog_reader,
                catalog_enabled=semantic_catalog_enabled,
                catalog_top_k=getattr(Config, "SEMANTIC_CATALOG_TOP_K", 8),
            ),
            enabled=True,
            catalog_reader=semantic_catalog_reader,
            delivery_sink=delivery_sink,
        ),)
        semantic_validation_stages = (SemanticValidationStage(
            SemanticChecker(mode=semantic_mode),
            enabled=True,
            mode=semantic_mode,
            delivery_sink=delivery_sink,
        ),)
        if getattr(Config, "SEMANTIC_REPAIR_ENABLED", False):
            semantic_repair_stages = (SemanticRepairStage(
                SemanticChecker(mode=semantic_mode),
                _dependency("semantic_repairer", defaults, dependencies, overrides)
                or SemanticRepairAgent(
                    custom_api_key=settings.custom_api_key,
                    custom_model=repair_model,
                ),
                enabled=True,
                mode=semantic_mode,
                max_attempts=getattr(Config, "SEMANTIC_REPAIR_MAX_ATTEMPTS", 1),
                delivery_sink=delivery_sink,
            ),)

    # Feature-flagged fan-out replaces only the three independent context
    # stages; every downstream stage and public contract is shared.
    return (
        database_stage,
        *context_stages,
        *semantic_context_stages,
        AnalysisAndReplanStage(
            analyzer_factory=_dependency(
                "analyzer_factory", dependency_values, dependencies, overrides,
            ),
            best_effort_generator=best_effort_sql_generator,
            best_effort_enabled=getattr(
                Config, "ANALYSIS_BEST_EFFORT_SQL_ENABLED", False,
            ),
            schema_finder=_dependency("schema_finder", dependency_values, dependencies, overrides),
            followup_generator=_dependency(
                "followup_generator", dependency_values, dependencies, overrides,
            ),
            max_rounds=getattr(Config, "SCHEMA_REEXPLORATION_ROUNDS", 3),
            timeout_seconds=analysis_timeout,
            delivery_sink=delivery_sink,
            normalize_descriptions_fn=normalize_descriptions,
            merge_table_results_fn=merge_table_results,
            apply_schema_budget_fn=apply_schema_budget,
        ),
        *semantic_repair_stages,
        *semantic_validation_stages,
        SqlGovernanceStage(
            evaluator=evaluator,
            governance_policy=policy,
            dialect_registry=dialect_registry,
            demo_detector=is_general_graph,
            delivery_sink=delivery_sink,
            timeout_seconds=getattr(Config, "QUERY_TIMEOUT_SECONDS", None),
        ),
        SqlExecutionAndHealingStage(
            healer=healer,
            governance_guard=evaluator,
            governance_policy=policy,
            dialect_registry=dialect_registry,
            timeout_seconds=getattr(Config, "QUERY_TIMEOUT_SECONDS", None),
            max_rows=getattr(Config, "QUERY_MAX_ROWS", None),
            delivery_sink=delivery_sink,
            max_healing_attempts=3,
            semantic_checker=(
                SemanticChecker(mode=semantic_mode) if semantic_enabled else None
            ),
            semantic_mode=semantic_mode,
        ),
        ResponseAndPersistenceStage(
            formatter=_dependency("formatter", dependency_values, dependencies, overrides),
            persistence=_dependency("persistence", dependency_values, dependencies, overrides),
            schema_modifying_checker=_dependency(
                "schema_modifying_checker", dependency_values, dependencies, overrides,
            ),
            timeout_seconds=getattr(
                Config, "RESPONSE_TIMEOUT_SECONDS",
                getattr(Config, "QUERY_TIMEOUT_SECONDS", None),
            ),
            delivery_sink=delivery_sink,
        ),
    )


def _history_for_assembly(chat_data: Any, _user_id: str) -> tuple[list[Any], list[Any], Any, bool]:
    """Read optional chat data without making assembly depend on a request."""

    if chat_data is None:
        return [], [], None, True
    try:
        history, results, instructions, use_rules = validate_and_truncate_chat(chat_data)
        return list(history), list(results or []), instructions, bool(use_rules)
    except Exception:  # pylint: disable=broad-exception-caught
        # The facade validates input before assembly.  This fallback keeps the
        # factory independently usable in wiring tests without hiding runtime
        # request validation errors.
        return (
            list(getattr(chat_data, "chat", []) or []),
            list(getattr(chat_data, "result", []) or []),
            getattr(chat_data, "instructions", None),
            bool(getattr(chat_data, "use_user_rules", True)),
        )


__all__ = ["DefaultPipelineSettings", "build_default_stages"]
