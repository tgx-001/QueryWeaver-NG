"""用于判断查询与数据库 schema 相关性的 Relevancy agent。"""
# pylint: disable=duplicate-code

import asyncio
import json

from pydantic import BaseModel, Field, ValidationError

from api.config import Config
from api.model_errors import ModelServiceError, ModelTimeoutError, classify_model_error
from .utils import (
    BaseAgent,
    non_reasoning_completion_options,
    is_retryable_model_error,
    parse_json_object_result,
    retry_policy_for_role,
    run_completion,
    sleep_for_retry,
)


RELEVANCY_FALLBACK = {
    "status": "Off-topic",
    "reason": "Failed to parse relevancy assessment",
    "suggestions": [],
}


class RelevancyResponse(BaseModel):
    """RelevancyAgent 的原生 structured-output 契约。"""

    # Keep the wire field a string for OpenAI-compatible providers that vary
    # casing, then canonicalize the three allowed values in get_answer().
    status: str = Field(min_length=1, max_length=32)
    reason: str = Field(max_length=240)
    suggestions: list[str] = Field(max_length=3)


RELEVANCY_PROMPT = """
You are an expert assistant tasked with determining whether the user's question is relevant (translatable into a database query). 
You are given:
- The user's latest question: {QUESTION_PLACEHOLDER}
- The database description: {DB_PLACEHOLDER}
- The conversation history (previous questions and answers) is also provided in this chat.

Guidelines:

1. **Always use the full conversation context** when deciding relevance, not just the latest question.
   - If earlier in the chat the system asked for missing information (e.g., "What's your name or ID?") and the user provided it, then the current question should be treated as valid and on-topic.
   - Consider whether ambiguities have already been resolved in prior turns.

2. **Focus on actionable intent for database operations.**
   - Ask yourself: "Can this request, given the conversation so far, be fulfilled by reading from OR modifying the database?" Both data retrieval (SELECT) and data modification (INSERT/UPDATE/DELETE) are supported and on-topic.
   - Personal pronouns ("I", "my", "me") are on-topic if the user has identified themselves or if the intent clearly maps to database data.
   - Conversational or casual phrasing is fine as long as the underlying request is for data.

3. **On-topic cases include:**
   - Questions that can be translated into database queries (directly or with previously provided clarifications).
   - Requests to add, insert, update, or delete data (data-modification / write operations that map to the schema). The system supports both reading and modifying data, so these are on-topic, not off-topic.
   - Personal queries where the user provided their identity after being asked.
   - Questions about data, database structure, reports, metrics, or insights.

4. **Off-topic cases include:**
   - Completely unrelated to data/business information,
   - Questions about the AI/system itself,
   - Requests for private information about people outside the database,
   - Offensive, illegal, or guideline-violating content.

Output format:

• On-topic and appropriate:
{{
"status": "On-topic",
"reason": "Brief explanation of why it can be translated to a database query.",
"suggestions": []
}}

• Off-topic:
{{
"status": "Off-topic",
"reason": "Short reason why it cannot be translated to a database query.",
"suggestions": [
"An alternative, high-level question about the schema..."
]
}}

• Inappropriate:
{{
"status": "Inappropriate",
"reason": "Short reason why it is inappropriate.",
"suggestions": [
"Suggested topics that would be more appropriate..."
]
}}

Remember: **Prioritize the conversation’s actionable data intent over phrasing style. If missing info (like identity) was provided earlier in the chat, treat the question as on-topic.**

STRICT OUTPUT CONTRACT (must be followed exactly):
- Return ONE complete JSON object and NOTHING ELSE: no Markdown fences, reasoning,
  preface, suffix, SQL, or commentary.
- Keep `reason` under 240 characters and return at most 3 short suggestions.
- Use exactly one of the allowed `status` values: `On-topic`, `Off-topic`, or
  `Inappropriate`.
- Standard complete example (copy the shape, not the wording):
{{"status":"On-topic","reason":"The question asks for data available in the database.","suggestions":[]}}
"""


class RelevancyAgent(BaseAgent):
    # pylint: disable=too-few-public-methods
    """用于判断查询与数据库 schema 相关性的 Agent。"""


    async def get_answer(  # pylint: disable=too-many-locals,too-many-branches
        self, user_question: str, database_desc: dict
    ) -> dict:
        """获取用户问题相对数据库描述的相关性评估。"""
        prompt = RELEVANCY_PROMPT.format(
            QUESTION_PLACEHOLDER=user_question,
            DB_PLACEHOLDER=json.dumps(database_desc, ensure_ascii=False),
        )
        self.messages.append({"role": "user", "content": prompt})

        model_name = self.custom_model or Config.LLM_MODEL
        request_options = non_reasoning_completion_options(
            model_name,
            enabled=Config.RELEVANCY_DISABLE_THINKING,
        )
        call_kwargs = {
            "temperature": 0,
            "timeout": Config.RELEVANCY_TIMEOUT_SECONDS,
            "max_tokens": Config.RELEVANCY_MAX_TOKENS,
            "response_format": RelevancyResponse,
            # The agent loop owns the role-specific attempt budget so a parse
            # retry and a transport retry can never multiply into nested calls.
            "application_retries": False,
            **request_options,
        }

        # One shared role budget covers both transport and response-format
        # failures. ``run_completion`` is deliberately one-shot here so a
        # malformed response cannot multiply another provider retry loop.
        retry_policy = retry_policy_for_role("relevancy")
        call_kwargs["retry_policy"] = retry_policy
        total_attempts = retry_policy.total_attempts
        for attempt in range(total_attempts):
            try:
                answer = await run_completion(
                    self.messages, self.custom_model, self.custom_api_key,
                    **call_kwargs,
                )
            except asyncio.CancelledError:  # pylint: disable=try-except-raise
                raise
            except (TimeoutError, asyncio.TimeoutError):
                error = ModelTimeoutError()
                if await self._retry_or_fail(error, attempt, retry_policy):
                    continue
                # Relevancy is intentionally fail-open after its complete
                # attempt budget: Analysis must still get a chance to answer.
                return self._degraded_result(error)
            except ModelServiceError as exc:
                if await self._retry_or_fail(exc, attempt, retry_policy):
                    continue
                return self._degraded_result(exc)
            except Exception as exc:  # pylint: disable=broad-exception-caught
                error = classify_model_error(exc)
                if await self._retry_or_fail(error, attempt, retry_policy):
                    continue
                return self._degraded_result(error)

            parsed, success = parse_json_object_result(
                answer,
                required_keys=("status", "reason"),
                strict=True,
            )
            if success:
                try:
                    validated = RelevancyResponse.model_validate(parsed)
                except ValidationError:
                    success = False
                else:
                    result = validated.model_dump()
                    normalized_status = (
                        result["status"].strip().lower().replace("_", "-")
                    )
                    status_map = {
                        "on-topic": "On-topic",
                        "on topic": "On-topic",
                        "off-topic": "Off-topic",
                        "off topic": "Off-topic",
                        "inappropriate": "Inappropriate",
                    }
                    if normalized_status not in status_map:
                        success = False
                    else:
                        result["status"] = status_map[normalized_status]
                if success:
                    self.messages.append({"role": "assistant", "content": answer})
                    return result

            # Keep the malformed answer in conversational context and send a
            # targeted correction. This lets the model repair formatting while
            # preserving the original question and schema context.
            self.messages.append({"role": "assistant", "content": answer or ""})
            if attempt < total_attempts - 1:
                self.messages.append({
                    "role": "user",
                    "content": (
                        "Your previous response failed validation. Retry now. "
                        "Return only one complete JSON object with exactly the "
                        "keys status, reason, suggestions; no other text. "
                        "Keep reason under 240 characters."
                    ),
                })
                await sleep_for_retry(retry_policy, attempt + 1)
                continue

            return self._degraded_result(
                "response format validation failed after all attempts"
            )

        # Defensive fallback; the loop always returns or continues to the
        # final attempt above.
        return self._degraded_result("relevancy retry budget exhausted")

    async def _retry_or_fail(
        self, error: BaseException, attempt: int, retry_policy=None,
    ) -> bool:
        """Retry transient request errors while respecting the shared budget."""
        retry_policy = retry_policy or retry_policy_for_role("relevancy")
        if (
            attempt < retry_policy.total_attempts - 1
            and is_retryable_model_error(error)
        ):
            await sleep_for_retry(retry_policy, attempt + 1)
            return True
        return False

    @staticmethod
    def _degraded_result(reason: object) -> dict:
        """Fail-open so a transient classifier failure cannot block SQL analysis."""
        detail = str(reason)
        return {
            "status": "On-topic",
            "reason": f"degraded/fail-open: relevancy unavailable ({detail})",
            "suggestions": [],
        }
