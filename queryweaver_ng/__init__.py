"""QueryWeaver-NG SDK — 无需服务器的 Text2SQL（Neo4j + Chroma）。

示例：
    ```python
    from queryweaver_ng import QueryWeaver

    async def main():
        qw = QueryWeaver(neo4j_password="secret")
        await qw.connect_database("postgresql://user:pass@host/mydb")
        result = await qw.query("mydb", "Show me all customers from NYC")
        print(result.sql_query)
    ```
"""

from queryweaver_ng.client import QueryWeaver
from queryweaver_ng.connection import StoresConnection
from queryweaver_ng.models import (
    ChatMessage,
    DatabaseConnection,
    QueryAnalysis,
    QueryMetadata,
    QueryRequest,
    QueryResult,
    RefreshResult,
    SchemaResult,
)

__all__ = [
    "QueryWeaver",
    "StoresConnection",
    "QueryResult",
    "QueryMetadata",
    "QueryAnalysis",
    "SchemaResult",
    "DatabaseConnection",
    "RefreshResult",
    "QueryRequest",
    "ChatMessage",
]

__version__ = "0.1.0"
