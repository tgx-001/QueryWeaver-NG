"""P1-2A dialect and opaque connection capabilities."""

from .connections import ConnectionRefError, ConnectionResolver, OpaqueConnectionRegistry
from .dialect import DialectAdapter, DialectError, DialectRegistry
from .factory import CapabilityFactoryError, LoaderCapabilityBundle, LoaderCapabilityFactory
from .sql_runner import LoaderSqlRunner, QueryRows, SqlExecutionError, SqlRunner
from .schema import ExtractedSchema, LoaderSchemaExtractor, SchemaCapabilityError, SchemaExtractor
from .schema_index import ChromaSchemaIndexAdapter, SchemaIndex, SchemaIndexError
from .schema_refresher import (
    ExistingSchemaRefresherAdapter,
    RefreshMode,
    SchemaRefresher,
    SchemaRefresherError,
)

__all__ = [
    "ConnectionRefError",
    "ConnectionResolver",
    "CapabilityFactoryError",
    "DialectAdapter",
    "DialectError",
    "DialectRegistry",
    "ExtractedSchema",
    "ExistingSchemaRefresherAdapter",
    "LoaderCapabilityBundle",
    "LoaderCapabilityFactory",
    "LoaderSchemaExtractor",
    "LoaderSqlRunner",
    "OpaqueConnectionRegistry",
    "QueryRows",
    "RefreshMode",
    "SchemaCapabilityError",
    "SchemaExtractor",
    "SchemaIndex",
    "SchemaIndexError",
    "SchemaRefresher",
    "SchemaRefresherError",
    "ChromaSchemaIndexAdapter",
    "SqlExecutionError",
    "SqlRunner",
]
