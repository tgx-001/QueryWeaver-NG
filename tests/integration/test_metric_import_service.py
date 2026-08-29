"""指标导入草稿、审核发布与审计状态测试。"""

import pytest

from api.metrics.import_service import (
    create_metric_import,
    delete_metric_import,
    publish_metric_import,
    update_metric_import_preview,
)
from api.metrics.models import Metric, MetricCaliber


pytestmark = pytest.mark.integration


def _metric(name="DAU"):
    return Metric(
        name=name,
        description="Daily active users",
        calibers=[MetricCaliber(name="login", formula="COUNT(DISTINCT user_id)")],
    )


async def test_create_metric_import_persists_preview(stores):
    item = await create_metric_import(
        "g", filename="metrics.md", content_type="text/markdown",
        sha256="a" * 64, metrics=[_metric()], db=stores,
    )
    assert item["status"] == "preview"
    assert item["metric_count"] == 1
    call = stores.neo4j.calls[-1]
    assert "MetricImport" in call["cypher"]
    assert '"name": "DAU"' in call["params"]["metrics_json"]


async def test_preview_can_be_edited(monkeypatch, stores):
    existing = {
        "import_id": "imp", "filename": "metrics.md", "content_type": "text/markdown",
        "sha256": "a" * 64, "status": "preview", "metric_count": 1,
        "created_at": 1, "published_at": None, "metrics": [_metric()],
    }

    async def fake_get(*_args, **_kwargs):
        return dict(existing)

    monkeypatch.setattr("api.metrics.import_service.get_metric_import", fake_get)
    updated = await update_metric_import_preview("g", "imp", [_metric("GMV")], db=stores)
    assert updated["metrics"][0].name == "GMV"
    assert "metrics_json" in stores.neo4j.calls[-1]["params"]


async def test_publish_is_idempotent_and_empty_preview_is_not_published(monkeypatch, stores):
    writes = []
    preview = {
        "import_id": "imp", "filename": "metrics.md", "content_type": "text/markdown",
        "sha256": "a" * 64, "status": "preview", "metric_count": 1,
        "created_at": 1, "published_at": None, "metrics": [_metric()],
    }

    async def fake_get(*_args, **_kwargs):
        return dict(preview)

    async def fake_write(*args, **kwargs):
        writes.append((args, kwargs))

    monkeypatch.setattr("api.metrics.import_service.get_metric_import", fake_get)
    monkeypatch.setattr("api.metrics.import_service.write_metrics", fake_write)
    published = await publish_metric_import("g", "imp", db=stores)
    assert published["status"] == "published"
    assert writes[0][1]["source_import_id"] == "imp"

    preview["metrics"] = []
    preview["metric_count"] = 0
    writes.clear()
    empty = await publish_metric_import("g", "imp", db=stores)
    assert empty["status"] == "preview"
    assert writes == []


async def test_published_import_is_retained(monkeypatch, stores):
    async def fake_get(*_args, **_kwargs):
        return {
            "import_id": "imp", "status": "published", "metrics": [],
            "filename": "x", "content_type": "", "sha256": "", "metric_count": 0,
            "created_at": 1, "published_at": 2,
        }

    monkeypatch.setattr("api.metrics.import_service.get_metric_import", fake_get)
    assert await delete_metric_import("g", "imp", db=stores) == "published"
