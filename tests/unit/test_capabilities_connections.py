"""Opaque connection registry and cleanup tests."""

from concurrent.futures import ThreadPoolExecutor

import pytest

from api.capabilities import ConnectionRefError, OpaqueConnectionRegistry


def test_registry_ref_repr_and_dict_never_expose_url_or_password():
    registry = OpaqueConnectionRegistry()
    url = "postgresql://user:password@db.example/sales"
    reference = registry.register(url)
    assert reference.startswith("conn_")
    assert registry.resolve(reference) == url
    assert url not in repr(registry)
    assert url not in repr(reference)
    assert "db.example" not in repr(registry.to_dict())
    assert registry.to_dict()["count"] == 1
    assert registry.remove(reference)
    assert not registry.remove(reference)


def test_registry_rejects_empty_and_unknown_refs_without_secret_details():
    registry = OpaqueConnectionRegistry()
    with pytest.raises(ConnectionRefError) as empty:
        registry.register("   ")
    assert empty.value.code == "invalid_connection_url"
    with pytest.raises(ConnectionRefError) as unknown:
        registry.resolve("conn_missing")
    assert unknown.value.code == "connection_ref_not_found"
    assert "missing" not in str(unknown.value)


def test_scoped_registry_cleanup_happens_on_exception_and_async_exception():
    registry = OpaqueConnectionRegistry()
    with pytest.raises(RuntimeError):
        with registry.scoped("mysql://u:p@host/db") as reference:
            assert registry.resolve(reference)
            raise RuntimeError("fixture")
    assert registry.to_dict()["count"] == 0

    async def run_scope():
        try:
            async with registry.ascoped("snowflake://u:p@account/db") as reference:
                assert registry.resolve(reference)
                raise RuntimeError("async fixture")
        except RuntimeError:
            pass

    import asyncio
    asyncio.run(run_scope())
    assert registry.to_dict()["count"] == 0


def test_registry_is_thread_safe_for_request_scoped_registration():
    registry = OpaqueConnectionRegistry()
    with ThreadPoolExecutor(max_workers=8) as executor:
        refs = list(executor.map(lambda index: registry.register(f"profile:{index}"), range(100)))
    assert len(set(refs)) == 100
    assert registry.to_dict()["count"] == 100
    registry.clear()
    assert registry.to_dict()["count"] == 0
