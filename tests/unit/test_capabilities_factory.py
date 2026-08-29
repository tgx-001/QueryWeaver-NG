"""Contract tests for loader capability construction and cleanup."""

import pytest

from api.capabilities import (
    CapabilityFactoryError,
    LoaderCapabilityFactory,
    OpaqueConnectionRegistry,
)
from api.capabilities import factory as factory_module


class FakeLoader:
    """Loader fixture used to keep factory tests offline."""

    @staticmethod
    def execute_sql_query(_sql_query, _db_url):
        return []


@pytest.mark.parametrize(
    ("url", "database_type"),
    [
        ("postgresql://user:password@db.example/sales", "postgresql"),
        ("mysql://user:password@db.example/sales", "mysql"),
        ("snowflake://user:password@account.example/sales", "snowflake"),
    ],
)
def test_factory_maps_supported_urls_to_opaque_immutable_bundle(monkeypatch, url, database_type):
    monkeypatch.setattr(factory_module, "get_database_type_and_loader", lambda _url: (database_type, FakeLoader))
    registry = OpaqueConnectionRegistry()
    factory = LoaderCapabilityFactory(registry=registry)

    bundle = factory.create(url)

    assert bundle.database_type == database_type
    assert bundle.dialect.database_type == database_type
    assert bundle.runner.loader_class is FakeLoader
    assert bundle.runner.connection_ref == bundle.connection_ref
    assert registry.resolve(bundle.connection_ref) == url
    assert url not in repr(bundle)
    assert url not in repr(bundle.runner)
    with pytest.raises(AttributeError):
        bundle.connection_ref = "conn_replaced"
    assert factory.release(bundle) is True
    assert registry.to_dict()["count"] == 0


@pytest.mark.parametrize("url", ["oracle://user:password@db.example/sales", "profile:local", ""])
def test_factory_rejects_unknown_or_empty_urls_without_registry_leak(url):
    registry = OpaqueConnectionRegistry()
    factory = LoaderCapabilityFactory(registry=registry)

    with pytest.raises(CapabilityFactoryError) as exc_info:
        factory.create(url)

    assert exc_info.value.code in {"invalid_connection_url", "unsupported_database_url"}
    assert "password" not in repr(exc_info.value)
    assert registry.to_dict()["count"] == 0


def test_factory_cleans_reference_when_runner_construction_fails(monkeypatch):
    monkeypatch.setattr(factory_module, "get_database_type_and_loader", lambda _url: ("postgresql", FakeLoader))

    def fail_runner(*_args, **_kwargs):
        raise RuntimeError("private construction detail")

    monkeypatch.setattr(factory_module, "LoaderSqlRunner", fail_runner)
    registry = OpaqueConnectionRegistry()
    factory = LoaderCapabilityFactory(registry=registry)

    with pytest.raises(CapabilityFactoryError) as exc_info:
        factory.create("postgresql://user:password@db.example/sales")

    assert exc_info.value.code == "capability_build_failed"
    assert "private construction" not in repr(exc_info.value)
    assert registry.to_dict()["count"] == 0


def test_factory_scoped_always_releases_reference(monkeypatch):
    monkeypatch.setattr(factory_module, "get_database_type_and_loader", lambda _url: ("postgresql", FakeLoader))
    registry = OpaqueConnectionRegistry()
    factory = LoaderCapabilityFactory(registry=registry)

    with pytest.raises(RuntimeError):
        with factory.scoped("postgresql://user:password@db.example/sales") as bundle:
            assert registry.to_dict()["count"] == 1
            assert bundle.runner.read_only is True
            raise RuntimeError("scope fixture")

    assert registry.to_dict()["count"] == 0
