"""Factory for dialect/connection/loader capability bundles."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from typing import Iterator, Optional

from api.core.pipeline import get_database_type_and_loader

from .connections import OpaqueConnectionRegistry
from .dialect import DialectAdapter, DialectError, DialectRegistry
from .sql_runner import LoaderSqlRunner


class CapabilityFactoryError(ValueError):
    """Stable factory error without URL details."""

    def __init__(self, code: str, public_message: str, *, cause: Optional[BaseException] = None):
        self.code = code
        self.public_message = public_message[:256]
        self.cause = cause
        super().__init__(self.public_message)

    def __repr__(self) -> str:
        return f"CapabilityFactoryError(code={self.code!r}, public_message={self.public_message!r})"


@dataclass(frozen=True, slots=True)
class LoaderCapabilityBundle:
    """Immutable references to a loader capability; no connection URL field."""

    database_type: str
    dialect: DialectAdapter
    connection_ref: str
    runner: LoaderSqlRunner

    def to_dict(self) -> dict[str, str]:
        return {
            "database_type": self.database_type,
            "dialect": self.dialect.database_type,
            "connection_ref": self.connection_ref,
        }

    def __repr__(self) -> str:
        return f"LoaderCapabilityBundle({self.to_dict()!r})"


def _strict_database_url(url: str) -> bool:
    lowered = url.lower()
    return lowered.startswith(("postgresql://", "postgres://", "mysql://", "snowflake://"))


class LoaderCapabilityFactory:
    """Build and release a loader capability without retaining URL ownership."""

    def __init__(
        self,
        *,
        registry: Optional[OpaqueConnectionRegistry] = None,
        dialect_registry: Optional[DialectRegistry] = None,
    ):
        self.registry = registry or OpaqueConnectionRegistry()
        self.dialect_registry = dialect_registry or DialectRegistry()

    def create(self, url: str, *, read_only: bool = True) -> LoaderCapabilityBundle:
        if not isinstance(url, str) or not url.strip():
            raise CapabilityFactoryError("invalid_connection_url", "Database connection URL must not be empty")
        if not _strict_database_url(url):
            raise CapabilityFactoryError("unsupported_database_url", "Unsupported database connection URL")
        try:
            database_type, loader_class = get_database_type_and_loader(url)
            if not database_type or loader_class is None:
                raise CapabilityFactoryError("unsupported_database_url", "Unsupported database connection URL")
            dialect = self.dialect_registry.get(database_type)
        except CapabilityFactoryError:  # pylint: disable=try-except-raise
            raise
        except (DialectError, ImportError, ModuleNotFoundError) as exc:
            raise CapabilityFactoryError(
                "capability_unavailable", "Database capability is unavailable", cause=exc,
            ) from None
        except Exception as exc:  # pylint: disable=broad-exception-caught
            raise CapabilityFactoryError(
                "capability_unavailable", "Database capability is unavailable", cause=exc,
            ) from None
        reference = None
        try:
            reference = self.registry.register(url)
            runner = LoaderSqlRunner(
                loader_class, reference, self.registry, dialect, read_only=read_only,
            )
            return LoaderCapabilityBundle(database_type, dialect, reference, runner)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            if reference is not None:
                self.registry.remove(reference)
            if isinstance(exc, CapabilityFactoryError):
                raise
            raise CapabilityFactoryError(
                "capability_build_failed", "Database capability could not be built", cause=exc,
            ) from None

    def release(self, bundle: LoaderCapabilityBundle) -> bool:
        return self.registry.remove(bundle.connection_ref)

    @contextmanager
    def scoped(self, url: str, *, read_only: bool = True) -> Iterator[LoaderCapabilityBundle]:
        bundle = self.create(url, read_only=read_only)
        try:
            yield bundle
        finally:
            self.release(bundle)


__all__ = [
    "CapabilityFactoryError",
    "LoaderCapabilityBundle",
    "LoaderCapabilityFactory",
]
