"""
HealerAgent - 专门用于修复 SQL 语法错误的专用 Agent。

该 Agent 只专注于纠正执行失败的 SQL 查询，不需要完整的图上下文。
它利用错误消息和失败的查询来生成修正后的版本。
"""
# pylint: disable=trailing-whitespace,line-too-long,too-many-arguments
# pylint: disable=too-many-positional-arguments,broad-exception-caught
# pylint: disable=mixed-line-endings,cell-var-from-loop

import asyncio
import inspect
import re
from typing import Dict, Callable, Any
from api.config import Config
from .utils import parse_json_object, retry_policy_for_role, run_completion


_URL_RE = re.compile(r"(?i)\b[a-z][a-z0-9+.-]*://[^\s'\";,)]*")
_SECRET_ASSIGNMENT_RE = re.compile(
    r"(?i)(password|api[_-]?key|token|secret|authorization|credential|dsn|url)"
    r"\s*[=:]\s*[^\s,;]+"
)


def _safe_error_context(value: Any, limit: int = 1000) -> str:
    """Bound private driver context before it reaches healer prompts/results."""

    text = str(value or "")
    text = _SECRET_ASSIGNMENT_RE.sub(r"\1=[redacted]", text)
    return _URL_RE.sub("[redacted-url]", text)[:limit]


class HealerAgent:
    """专门修复 SQL 语法错误的 Agent。"""
    
    def __init__(
        self,
        max_healing_attempts: int = 3,
        custom_api_key: str = None,
        custom_model: str = None,
    ):
        """初始化 healer agent。
        
        参数:
            max_healing_attempts: 放弃前最多的修复尝试次数
        """
        self.max_healing_attempts = max_healing_attempts
        self.custom_api_key = custom_api_key
        self.custom_model = custom_model
        self.messages = []
    
    @staticmethod
    def validate_sql_syntax(sql_query: str) -> dict:
        """
        校验 SQL 查询的基本语法错误。
        类似于 text-to-cypher PR 中的 CypherValidator。
        
        参数:
            sql_query: 要校验的 SQL 查询
            
        返回:
            包含 'is_valid'、'errors' 和 'warnings' 键的 dict
        """
        errors = []
        warnings = []
        
        query = sql_query.strip()
        
        # 检查查询是否为空
        if not query:
            errors.append("Query is empty")
            return {"is_valid": False, "errors": errors, "warnings": warnings}
        
        # 检查基本的 SQL 关键字
        query_upper = query.upper()
        has_sql_keywords = any(
            kw in query_upper for kw in ["SELECT", "INSERT", "UPDATE", "DELETE", "WITH", "CREATE"]
        )
        if not has_sql_keywords:
            errors.append("Query does not contain valid SQL keywords")
        
        # 检查危险操作（用于开发/测试安全）
        dangerous_patterns = [
            r'\bDROP\s+TABLE\b', r'\bTRUNCATE\b', r'\bDELETE\s+FROM\s+\w+\s*;?\s*$'
        ]
        for pattern in dangerous_patterns:
            if re.search(pattern, query_upper):
                warnings.append(f"Query contains potentially dangerous operation: {pattern}")
        
        # 检查括号是否匹配
        paren_count = 0
        for char in query:
            if char == '(':
                paren_count += 1
            elif char == ')':
                paren_count -= 1
                if paren_count < 0:
                    errors.append("Unbalanced parentheses in query")
                    break
        if paren_count != 0:
            errors.append("Unbalanced parentheses in query")
        
        # 检查 SELECT 查询是否有正确的结构
        if query_upper.startswith("SELECT") or "SELECT" in query_upper:
            if "FROM" not in query_upper and "DUAL" not in query_upper:
                warnings.append("SELECT query missing FROM clause")
        
        return {
            "is_valid": len(errors) == 0,
            "errors": errors,
            "warnings": warnings
        }
    
    def _build_healing_prompt(
        self,
        failed_sql: str,
        error_message: str,
        db_description: str,
        question: str,
        database_type: str
    ) -> str:
        """构建用于 SQL 查询修复的聚焦提示词。"""
        
        # 分析错误以提供针对性提示
        error_hints = self._analyze_error(error_message, database_type)
        
        prompt = f"""You are a SQL query debugging expert. Your task is to fix a SQL query that failed execution.

DATABASE TYPE: {database_type.upper()}

FAILED SQL QUERY:
```sql
{failed_sql}
```

EXECUTION ERROR:
{error_message}

{f"ORIGINAL QUESTION: {question}" if question else ""}

{f"DATABASE INFO: {db_description}"}

COMMON ERROR PATTERNS:
{error_hints}

YOUR TASK:
1. Identify the exact cause of the error
2. Fix ONLY what's broken - don't rewrite the entire query
3. Ensure the fix is compatible with {database_type.upper()}
4. Maintain the original query logic and intent

CRITICAL RULES FOR {database_type.upper()}:
"""
        
        if database_type == "sqlite":
            prompt += """
- SQLite does NOT support EXTRACT() function - use strftime() instead
  * EXTRACT(YEAR FROM date_col) → strftime('%Y', date_col)
  * EXTRACT(MONTH FROM date_col) → strftime('%m', date_col)
  * EXTRACT(DAY FROM date_col) → strftime('%d', date_col)
- SQLite column/table names are case-insensitive BUT must exist
- SQLite uses double quotes "column" for identifiers with special characters
- Use backticks `column` for compatibility
- No schema qualifiers (database.table.column)
"""
        elif database_type == "postgresql":
            prompt += """
- PostgreSQL is case-sensitive - use double quotes for mixed-case identifiers
- EXTRACT() is supported: EXTRACT(YEAR FROM date_col)
- Column references must match exact case when quoted
"""
        
        prompt += """
RESPONSE FORMAT (valid JSON only):
{
  "sql_query": "-- your fixed SQL query here",
  "confidence": 85,
  "explanation": "Brief explanation of what was fixed",
  "changes_made": ["Changed EXTRACT to strftime", "Fixed column casing"]
}

IMPORTANT:
- Return ONLY the JSON object, no other text
- Fix ONLY the specific error, preserve the rest
- Test your fix mentally before responding
- If error is about a column/table name, check spelling carefully
"""
        
        return prompt
    
    async def heal_and_execute(  # pylint: disable=too-many-locals
        self,
        initial_sql: str,
        initial_error: str,
        execute_sql_func: Callable[[str], Any],
        db_description: str = "",
        question: str = "",
        database_type: str = "sqlite"
    ) -> Dict[str, Any]:
        """迭代修复并执行 SQL 查询，直到成功或达到最大尝试次数。
        
        该方法在 healer 与数据库之间创建一个对话循环:
        1. 用失败的 SQL 和错误（包括语法校验）构建一次初始提示词
        2. 循环: 调用 LLM → 解析修复后的 SQL → 执行 → 检查是否成功
        3. 成功后返回结果
        4. 失败且不是最后一次尝试时，加入错误反馈并重复
        5. 最后一次尝试仍失败时，返回失败
        
        参数:
            initial_sql: 最初执行失败的 SQL 查询
            initial_error: 最初执行失败的错误消息
            execute_sql_func: 执行 SQL 并返回结果或抛出异常的函数
            db_description: 可选的数据库描述
            question: 可选的原始问题
            database_type: 数据库类型（sqlite、postgresql、mysql 等）
            
        返回:
            Dict，包含:
                - success: 修复是否成功
                - sql_query: 最终的 SQL 查询（修复后或原始）
                - query_results: 成功执行的查询结果（如果 success=True）
                - attempts: 已进行的修复尝试次数
                - final_error: 最终的错误消息（如果 success=False）
        """
        self.messages = []
        
        # 校验 SQL 语法，以获得额外的错误上下文
        validation_result = self.validate_sql_syntax(initial_sql)
        additional_context = ""
        if validation_result["errors"]:
            additional_context += f"\nSyntax errors: {', '.join(validation_result['errors'])}"
        if validation_result["warnings"]:
            additional_context += f"\nWarnings: {', '.join(validation_result['warnings'])}"
        # 用校验上下文增强错误消息
        enhanced_error = _safe_error_context(initial_error) + additional_context
        
        # 在循环前构建一次初始提示词
        prompt = self._build_healing_prompt(
            failed_sql=initial_sql,
            error_message=enhanced_error,
            db_description=db_description,
            question=question,
            database_type=database_type
        )
        self.messages.append({"role": "user", "content": prompt})
        
        for attempt in range(self.max_healing_attempts):
            # 调用 LLM
            content = await run_completion(
                self.messages,
                self.custom_model,
                self.custom_api_key,
                temperature=0.1,
                max_tokens=2000,
                # Healer is the repair role.  Its outer loop counts distinct
                # candidate SQL repairs; the explicit role policy bounds only
                # transient provider failures and avoids inheriting a policy
                # for an unrelated stage.
                retry_policy=retry_policy_for_role("repair"),
            )
            self.messages.append({"role": "assistant", "content": content})
            
            # 解析响应
            result = parse_json_object(
                content,
                required_keys=("sql_query",),
                fallback={"sql_query": ""},
            )
            healed_sql = result.get("sql_query", "")
            
            # 对数据库执行
            error = None
            async def _execute_candidate() -> Any:
                """Await async callbacks directly; isolate sync callbacks in a thread."""

                callback_is_async = inspect.iscoroutinefunction(execute_sql_func)
                callback_is_async = callback_is_async or inspect.iscoroutinefunction(
                    getattr(execute_sql_func, "__call__", None),
                )
                if callback_is_async:
                    result = execute_sql_func(healed_sql)
                else:
                    result = await asyncio.to_thread(execute_sql_func, healed_sql)
                if inspect.isawaitable(result):
                    return await result
                return result

            try:
                if not healed_sql.strip():
                    raise ValueError("Healer returned no SQL query")
                query_results = await asyncio.wait_for(
                    _execute_candidate(), timeout=Config.QUERY_TIMEOUT_SECONDS,
                )
            except Exception as e:
                error = _safe_error_context(e)
            
            # 检查是否成功
            if error is None:
                # 成功!
                return {
                    "success": True,
                    "sql_query": healed_sql,
                    "query_results": query_results,
                    "attempts": attempt + 1,
                    "final_error": None
                }
            
            # 失败 - 检查是否为最后一次尝试
            if attempt >= self.max_healing_attempts - 1:
                return {
                    "success": False,
                    "sql_query": healed_sql,
                    "query_results": None,
                    "attempts": attempt + 1,
                    "final_error": error
                }
            
            # 不是最后一次尝试 - 加入反馈并继续
            feedback = f"""The healed query failed with error:

```sql
{healed_sql}
```

ERROR:
{error}

Please fix this error."""
            self.messages.append({"role": "user", "content": feedback})
        
        # 回退返回值
        return {
            "success": False,
            "sql_query": initial_sql,
            "query_results": None,
            "attempts": self.max_healing_attempts,
            "final_error": _safe_error_context(initial_error)
        }
        
    
    def _analyze_error(self, error_message: str, database_type: str) -> str:
        """分析错误消息并提供针对性提示。"""
        
        error_lower = error_message.lower()
        hints = []
        
        # 常见的 SQLite 错误
        if database_type == "sqlite":
            if "near \"from\"" in error_lower or "syntax error" in error_lower:
                hints.append("⚠️  EXTRACT() is NOT supported in SQLite - use strftime() instead!")
                hints.append("   Example: strftime('%Y', date_column) for year")
            
            if "no such column" in error_lower:
                hints.append("⚠️  Column name doesn't exist - check spelling and case")
                hints.append("   SQLite is case-insensitive but the column must exist")
            
            if "no such table" in error_lower:
                hints.append("⚠️  Table name doesn't exist - check spelling")
            
            if "ambiguous column" in error_lower:
                hints.append("⚠️  Ambiguous column - use table alias: table.column or alias.column")
        
        # PostgreSQL 错误
        elif database_type == "postgresql":
            if "column" in error_lower and "does not exist" in error_lower:
                hints.append("⚠️  Column case mismatch - PostgreSQL is case-sensitive")
                hints.append('   Use double quotes for mixed-case: "ColumnName"')
            
            if "relation" in error_lower and "does not exist" in error_lower:
                hints.append("⚠️  Table doesn't exist or case mismatch")
        
        # 没有匹配到特定模式时的通用提示
        if not hints:
            hints.append("⚠️  Check syntax compatibility with " + database_type.upper())
            hints.append("⚠️  Verify column and table names exist")
        
        return "\n".join(hints)
