"""text2sql API 的实用工具函数。

LLM 调用通过 ``asyncio.to_thread`` 进行线程池化，因此事件循环
绝不会被阻塞（见 docs/06-agents.md）。
"""

import asyncio
import json
from typing import Dict, List, Optional, TypedDict

from litellm import completion, batch_completion

from api.config import Config


class ForeignKeyInfo(TypedDict):
    """外键约束信息。"""
    constraint_name: str
    column: str
    referenced_table: str
    referenced_column: str


class ColumnInfo(TypedDict):
    """列元数据信息。"""
    type: str
    null: str
    key: str
    description: str
    default: Optional[str]
    sample_values: List[str]


class TableInfo(TypedDict):
    """表元数据信息。"""
    description: str
    columns: Dict[str, ColumnInfo]
    foreign_keys: List[ForeignKeyInfo]
    col_descriptions: List[str]


async def create_combined_description(  # pylint: disable=too-many-locals
    table_info: Dict[str, TableInfo], batch_size: int = 10
) -> Dict[str, TableInfo]:
    """根据一个表描述的字典创建合并后的描述。

    原地修改 ``table_info``，将每个表的 ``description`` 设置为
    LLM 生成的一句话摘要（见 docs/03-schema-extraction.md）。
    当 LLM 失败或返回为空时回退为表名。
    """
    if not isinstance(table_info, dict):
        raise TypeError("table_info must be a dictionary keyed by table name.")

    system_prompt = (
        "You are a database table description generator. "
        "Generate ONE concise sentence starting with the table name, "
        "describing what the table stores, using present tense. "
        "Do not add explanations."
    )
    user_prompt_template = (
        "Table Name: {table_name}\n"
        "Table Schema: {table_prop}\n"
        "Provide a concise description of this table."
    )

    messages_list = []
    table_keys = []
    for table_name, table_prop in table_info.items():
        table_prop = table_prop.copy()
        table_prop.pop("col_descriptions", None)
        messages = [
            {"role": "system", "content": system_prompt},
            {
                "role": "user",
                "content": user_prompt_template.format(
                    table_name=table_name, table_prop=json.dumps(table_prop)
                ),
            },
        ]
        messages_list.append(messages)
        table_keys.append(table_name)

    for batch_start in range(0, len(messages_list), batch_size):
        batch_messages = messages_list[batch_start : batch_start + batch_size]
        try:
            response = await asyncio.to_thread(
                batch_completion,
                model=Config.COMPLETION_MODEL,
                api_key=Config.LLM_API_KEY,
                api_base=Config.LLM_BASE_URL,
                messages=batch_messages,
                temperature=0,
                max_tokens=50,
            )
        except Exception:  # pylint: disable=broad-exception-caught
            response = [Exception("batch_completion failed")] * len(batch_messages)

        for offset, batch_response in enumerate(response):
            table_index = batch_start + offset
            if table_index >= len(table_keys):
                break
            table_name = table_keys[table_index]
            if isinstance(batch_response, Exception):
                table_info[table_name]["description"] = table_name
            else:
                msg_content = batch_response.choices[0].message["content"]
                content = msg_content.strip() if msg_content else table_name
                table_info[table_name]["description"] = content

    return table_info


async def generate_db_description(
    db_name: str,
    table_names: List[str],
    temperature: float = 0.5,
    max_tokens: int = 150,
) -> str:
    """生成数据库的简短描述（见 docs/03-schema-extraction.md）。"""
    if not isinstance(db_name, str):
        raise TypeError("database_name must be a string.")
    if not isinstance(table_names, list):
        raise TypeError("table_names must be a list of strings.")
    if not all(isinstance(table, str) for table in table_names):
        raise ValueError("All items in table_names must be strings.")
    if not table_names:
        return f"{db_name} is a database with no tables."

    if len(table_names) == 1:
        tables_formatted = table_names[0]
    elif len(table_names) == 2:
        tables_formatted = " and ".join(table_names)
    else:
        tables_formatted = ", ".join(table_names[:-1]) + f", and {table_names[-1]}"

    prompt = (
        f"You are a helpful assistant. Generate a concise description of "
        f"the database named '{db_name}' which contains the following tables: "
        f"{tables_formatted}.\n\nDescription:"
    )

    response = await asyncio.to_thread(
        completion,
        model=Config.COMPLETION_MODEL,
        api_key=Config.LLM_API_KEY,
        api_base=Config.LLM_BASE_URL,
        messages=[
            {"role": "system", "content": "You are a helpful assistant."},
            {"role": "user", "content": prompt},
        ],
        temperature=temperature,
        max_tokens=max_tokens,
        n=1,
        stop=None,
    )
    return response.choices[0].message["content"]
