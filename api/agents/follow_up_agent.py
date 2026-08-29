"""用于在查询失败或跑题时生成有帮助问题的 Follow-up agent。"""

from .utils import BaseAgent, run_completion


FOLLOW_UP_GENERATION_PROMPT = """
You are a helpful database expert. A colleague asked a question, but their query can’t run correctly.

Context:
- Question: "{QUESTION}"
- Translatability: {IS_TRANSLATABLE}
- Missing info: {MISSING_INFO}
- Ambiguities: {AMBIGUITIES}
- Analysis: {EXPLANATION}

Your task:
- Write a **very short response (max 2 sentences, under 40 words total)**.
- Sentence 1: Acknowledge warmly and show willingness to help, without being technical.
- Sentence 2: Ask for the specific missing information in natural, conversational language.
- **If the query uses "I", "my", or "me" → always ask who they are (name, employee ID, or username).**
- Use warm, natural wording like “I need to know who you are” instead of “provide your ID.”
- Keep the tone friendly, encouraging, and solution-focused — like a helpful colleague, not a system.

Example responses (personal queries):
- "I'd love to help find your employees! What's your name or employee ID so I can look up who reports to you?"
- "Happy to help with your data! Who should I look up — what's your username or employee ID?"
- "I can definitely help! Could you tell me your name or ID so I know which records are yours?"
"""


class FollowUpAgent(BaseAgent):  # pylint: disable=too-few-public-methods
    """用于在查询失败或跑题时生成有帮助后续问题的 Agent。"""

    async def generate_follow_up_question(
        self,
        user_question: str,
        analysis_result: dict
    ) -> str:
        """
        根据失败的 SQL 翻译生成有帮助的后续问题。
        
        参数:
            user_question: 用户的原始问题
            analysis_result: Analysis agent 的输出 
            schema_info: 数据库 schema 信息
            found_tables: find 函数找到的表
            
        返回:
            str: 对话式的后续响应
        """

        # 从分析结果中提取关键信息
        is_translatable = (
            analysis_result.get("is_sql_translatable", False)
            if analysis_result else False
        )
        missing_info = analysis_result.get("missing_information", []) if analysis_result else []
        ambiguities = analysis_result.get("ambiguities", []) if analysis_result else []
        explanation = (analysis_result.get("explanation", "No detailed explanation available")
                        if analysis_result else "No analysis result available")
        # 准备提示词
        prompt = FOLLOW_UP_GENERATION_PROMPT.format(
            QUESTION=user_question,
            IS_TRANSLATABLE=is_translatable,
            MISSING_INFO=missing_info,
            AMBIGUITIES=ambiguities,
            EXPLANATION=explanation
        )

        try:
            response = await run_completion(
                [{"role": "user", "content": prompt}],
                self.custom_model, self.custom_api_key, temperature=0.9
            )
            return response.strip()

        except Exception: # pylint: disable=broad-exception-caught
            # 调用 LLM 失败时的回退响应
            return "Sorry, I couldn't generate a follow-up. Could you clarify your question a bit?"
