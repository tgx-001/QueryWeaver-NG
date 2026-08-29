import asyncio
import os

from queryweaver_ng import QueryRequest, QueryWeaver


async def main():
    async with QueryWeaver(user_id="e2e-local") as qw:
        connected = await qw.connect_database(
            os.environ["SOURCE_DATABASE_URL"]
        )
        assert connected.success, connected.message

        schema = await qw.get_schema(connected.database_id)
        assert schema.nodes, "Schema is empty"

        result = await qw.query(
            connected.database_id,
            QueryRequest(
                question=os.environ["E2E_QUESTION"],
                use_memory=False,
            ),
        )

        print("database:", connected.database_id)
        print("schema tables:", len(schema.nodes))
        print("sql:", result.sql_query)
        print("rows:", len(result.results))
        print("error:", result.error_message)

        assert result.sql_query
        assert result.error_message is None


asyncio.run(main())