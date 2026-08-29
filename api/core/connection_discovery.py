"""安全地发现数据库服务器上可访问的数据库。"""

from __future__ import annotations

import asyncio
from typing import Literal
from urllib.parse import quote, urlencode

from pydantic import BaseModel, Field, model_validator


DatabaseType = Literal["postgresql", "mysql", "snowflake"]


class DatabaseServerRequest(BaseModel):
    """不包含目标数据库名的服务器连接参数。"""

    database_type: DatabaseType
    host: str = ""
    port: int | None = Field(default=None, ge=1, le=65535)
    username: str
    password: str
    account: str = ""
    warehouse: str = ""
    role: str = ""

    @model_validator(mode="after")
    def validate_provider_fields(self):
        if not self.username.strip() or not self.password:
            raise ValueError("Username and password are required")
        if self.database_type in ("postgresql", "mysql") and not self.host.strip():
            raise ValueError("Host is required")
        if self.database_type == "snowflake":
            if not self.account.strip() or not self.warehouse.strip():
                raise ValueError("Snowflake account and warehouse are required")
        return self


class DatabaseConnectRequest(DatabaseServerRequest):
    """包含用户选定数据库的连接参数。"""

    database: str
    schema_name: str = "PUBLIC"

    @model_validator(mode="after")
    def validate_database(self):
        if not self.database.strip():
            raise ValueError("Database is required")
        return self


def build_connection_url(request: DatabaseConnectRequest) -> str:
    """把结构化表单安全编码为已有加载器支持的连接 URL。"""
    user = quote(request.username, safe="")
    password = quote(request.password, safe="")
    database = quote(request.database, safe="")
    if request.database_type == "postgresql":
        port = request.port or 5432
        return f"postgresql://{user}:{password}@{request.host}:{port}/{database}"
    if request.database_type == "mysql":
        port = request.port or 3306
        return f"mysql://{user}:{password}@{request.host}:{port}/{database}"

    schema = quote(request.schema_name or "PUBLIC", safe="")
    query = {"warehouse": request.warehouse}
    if request.role:
        query["role"] = request.role
    return (
        f"snowflake://{user}:{password}@{request.account}/{database}/{schema}?"
        f"{urlencode(query)}"
    )


def _discover_sync(request: DatabaseServerRequest) -> list[str]:
    """在 worker 线程内调用同步数据库驱动。"""
    if request.database_type == "postgresql":
        import psycopg2  # pylint: disable=import-outside-toplevel

        with psycopg2.connect(
            host=request.host, port=request.port or 5432, user=request.username,
            password=request.password, dbname="postgres", connect_timeout=10,
        ) as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT datname FROM pg_database "
                    "WHERE datallowconn AND NOT datistemplate ORDER BY datname"
                )
                return [str(row[0]) for row in cursor.fetchall()]

    if request.database_type == "mysql":
        import pymysql  # pylint: disable=import-outside-toplevel

        connection = pymysql.connect(
            host=request.host, port=request.port or 3306, user=request.username,
            password=request.password, connect_timeout=10, read_timeout=10,
        )
        try:
            with connection.cursor() as cursor:
                cursor.execute("SHOW DATABASES")
                system = {"information_schema", "mysql", "performance_schema", "sys"}
                return sorted(str(row[0]) for row in cursor.fetchall() if row[0] not in system)
        finally:
            connection.close()

    import snowflake.connector  # pylint: disable=import-outside-toplevel

    params = {
        "account": request.account,
        "user": request.username,
        "password": request.password,
        "warehouse": request.warehouse,
        "login_timeout": 10,
        "network_timeout": 20,
    }
    if request.role:
        params["role"] = request.role
    connection = snowflake.connector.connect(**params)
    try:
        cursor = connection.cursor()
        try:
            cursor.execute("SHOW DATABASES")
            columns = [item[0].lower() for item in cursor.description]
            name_index = columns.index("name")
            return sorted(str(row[name_index]) for row in cursor.fetchall())
        finally:
            cursor.close()
    finally:
        connection.close()


async def discover_databases(request: DatabaseServerRequest) -> list[str]:
    """异步发现当前凭据可访问的数据库名称。"""
    return await asyncio.wait_for(asyncio.to_thread(_discover_sync, request), timeout=30)
