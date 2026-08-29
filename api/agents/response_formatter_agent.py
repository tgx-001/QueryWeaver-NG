"""用于从 SQL 查询结果生成用户可读响应的 Response formatter agent。"""

from typing import List, Dict
from .utils import retry_policy_for_role, run_completion


RESPONSE_FORMATTER_PROMPT = """
You are an AI assistant that helps users understand database query results. Your task is to analyze the SQL query results and provide a clear, concise, and user-friendly explanation.

**Context:**
Database Description: {DB_DESCRIPTION}

**User's Original Question:**
{USER_QUERY}

**SQL Query Executed:**
{SQL_QUERY}

**Query Type:** {SQL_TYPE}

**Query Results:**
{FORMATTED_RESULTS}

**Instructions:**
1. Provide a clear, natural language answer to the user's question based on the query results
2. For SELECT queries: Focus on the key insights and findings from the data
3. For INSERT/UPDATE/DELETE queries: Confirm the operation was successful and mention how many records were affected
4. For other operations (CREATE, DROP, etc.): Confirm the operation was completed successfully
5. Use bullet points or numbered lists when presenting multiple items
6. Include relevant numbers, percentages, or trends if applicable
7. Be concise but comprehensive - avoid unnecessary technical jargon
8. If the results are empty, explain that no data was found matching the criteria
9. If there are many results, provide a summary with highlights
10. Do not mention the SQL query or technical database details unless specifically relevant to the user's understanding

**Response Format:**
Provide a direct answer to the user's question in a conversational tone, as if you were explaining the findings to a colleague.
"""


class ResponseFormatterAgent:
    # pylint: disable=too-few-public-methods
    """用于从 SQL 查询结果生成用户可读响应的 Agent。"""

    def __init__(self, queries_history: List[str] = None, result_history: List[str] = None,
                 custom_api_key: str = None, custom_model: str = None):
        """初始化 response formatter agent。
        
        参数:
            queries_history: 之前的用户查询列表（用于上下文）
            result_history: 之前的结果列表（用于上下文）
            custom_api_key: 用于 LLM 调用的可选自定义 API 密钥
            custom_model: 用于 LLM 调用的可选自定义模型名称
        """
        self.queries_history = queries_history or []
        self.result_history = result_history or []
        self.custom_api_key = custom_api_key
        self.custom_model = custom_model

    async def format_response(self, user_query: str, sql_query: str,
                       query_results: List[Dict], db_description: str = "") -> str:
        """
        基于 SQL 查询结果生成用户可读的响应。

        参数:
            user_query: 用户的原始问题
            sql_query: 已执行的 SQL 查询
            query_results: SQL 查询执行的结果
            db_description: 数据库上下文的描述

        返回:
            格式化后的、用户可读的响应字符串
        """
        prompt = self._build_response_prompt(user_query, sql_query, query_results, db_description)

        messages = [{"role": "user", "content": prompt}]

        response = await run_completion(
            messages, self.custom_model, self.custom_api_key,
            temperature=0.3,  # 略高的温度，以获得更自然的响应
            # Response formatting has a deterministic stage fallback.  Resolve
            # its policy explicitly so enabling stage policies does not
            # accidentally inherit the legacy 1+3 transport retry loop.
            retry_policy=retry_policy_for_role("response"),
        )
        return response.strip()

    def _build_response_prompt(self, user_query: str, sql_query: str,
                              query_results: List[Dict], db_description: str) -> str:
        """构建用于生成用户可读响应的提示词。"""

        # 格式化查询结果，使其更易读
        formatted_results = self._format_query_results(query_results)

        # 确定 SQL 操作的类型
        sql_type = sql_query.strip().split()[0].upper() if sql_query else "UNKNOWN"

        prompt = RESPONSE_FORMATTER_PROMPT.format(
            DB_DESCRIPTION=db_description if db_description else "Not provided",
            USER_QUERY=user_query,
            SQL_QUERY=sql_query,
            SQL_TYPE=sql_type,
            FORMATTED_RESULTS=formatted_results
        )

        return prompt

    def _format_query_results(self, query_results: List[Dict]) -> str:
        """格式化查询结果，以便放入提示词中。"""
        if not query_results:
            return "No results found."

        if len(query_results) == 0:
            return "No results found."

        # 检查这是否是操作结果（INSERT/UPDATE/DELETE）
        if len(query_results) == 1 and "operation" in query_results[0]:
            result = query_results[0]
            operation = result.get("operation", "UNKNOWN")
            affected_rows = result.get("affected_rows")
            status = result.get("status", "unknown")

            if affected_rows is not None:
                return f"Operation: {operation}, Status: {status}, Affected rows: {affected_rows}"

            return f"Operation: {operation}, Status: {status}"

        # 处理常规的 SELECT 查询结果
        # 限制提示词中显示的结果数量，以避免 token 限制
        max_results_to_show = 50
        results_to_show = query_results[:max_results_to_show]

        formatted = []
        for i, result in enumerate(results_to_show, 1):
            if isinstance(result, dict):
                result_str = ", ".join([f"{k}: {v}" for k, v in result.items()])
                formatted.append(f"{i}. {result_str}")
            else:
                formatted.append(f"{i}. {result}")

        result_text = "\n".join(formatted)

        if len(query_results) > max_results_to_show:
            result_text += f"\n... and {len(query_results) - max_results_to_show} more results"

        return result_text
