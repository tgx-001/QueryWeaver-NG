"""QueryWeaver-NG 向量存储层的 Chroma 适配器。

Chroma 没有异步客户端，因此每个调用都包装在 ``asyncio.to_thread`` 中
（见 docs/02-storage-layer.md）。Embeddings 始终由调用方（经由 LiteLLM）
计算后显式传入——不使用 Chroma 内置的 embedding 函数，从而保留统一的
OpenAI-compatible embedding 端点边界。

四个固定的 collection 在此定义：schema 表、schema 列、查询内存和业务指标。
"""

import asyncio
import logging
from typing import Any, Optional

import chromadb
from chromadb.api.models.Collection import Collection

from api.config import Config

log = logging.getLogger(__name__)


class ChromaStore:
    """Chroma 客户端的异步包装，暴露四个固定的 collection。"""

    def __init__(
        self,
        mode: Optional[str] = None,
        path: Optional[str] = None,
        host: Optional[str] = None,
        port: Optional[int] = None,
    ) -> None:
        self.mode = mode or Config.CHROMA_MODE
        if self.mode == "http":
            self.client = chromadb.HttpClient(
                host=host or Config.CHROMA_HOST,
                port=port or Config.CHROMA_PORT,
            )
        else:
            self.client = chromadb.PersistentClient(
                path=path or Config.CHROMA_PATH,
            )

    # ------------------------------------------------------------------
    # 同步辅助函数（在 asyncio.to_thread 内运行）
    # ------------------------------------------------------------------

    def _get_or_create(self, name: str) -> Collection:
        return self.client.get_or_create_collection(
            name=name,
            metadata={"hnsw:space": "l2"},
        )

    def _get(self, name: str) -> Collection:
        return self.client.get_collection(name=name)

    # ------------------------------------------------------------------
    # 异步公开 API
    # ------------------------------------------------------------------

    async def get_or_create_collection(self, name: str) -> Collection:
        """返回一个 collection（必要时创建）；在线程池中执行。"""
        return await asyncio.to_thread(self._get_or_create, name)

    async def get_collection(self, name: str) -> Optional[Collection]:
        """返回一个 collection；若不存在则返回 None。"""
        return await asyncio.to_thread(self._get, name)

    async def upsert(
        self,
        collection: str,
        ids: list[str],
        embeddings: list[list[float]],
        documents: list[str],
        metadatas: list[dict],
    ) -> None:
        """对 collection 进行幂等 upsert。"""
        def _do() -> None:
            col = self._get_or_create(collection)
            col.upsert(
                ids=ids,
                embeddings=embeddings,
                documents=documents,
                metadatas=metadatas,
            )
        await asyncio.to_thread(_do)

    async def query(
        self,
        collection: str,
        query_embeddings: list[list[float]],
        n_results: int,
        where: Optional[dict] = None,
    ) -> dict:
        """向量召回；返回 Chroma 的 ``{ids, distances, metadatas, ...}``。"""
        def _do() -> dict:
            col = self._get_or_create(collection)
            kwargs: dict[str, Any] = {
                "query_embeddings": query_embeddings,
                "n_results": n_results,
            }
            if where:
                kwargs["where"] = where
            return col.query(**kwargs)
        return await asyncio.to_thread(_do)

    async def delete(self, collection: str, where: dict) -> None:
        """删除匹配某 metadata 过滤器的文档。"""
        def _do() -> None:
            try:
                col = self._get(collection)
                col.delete(where=where)
            except Exception as exc:  # collection 缺失时视为无操作
                log.debug("Chroma delete skipped for %s: %s", collection, exc)
        await asyncio.to_thread(_do)

    async def get(
        self,
        collection: str,
        where: dict,
        include: Optional[list[str]] = None,
    ) -> dict:
        """读取匹配过滤器的文档（metadata）—— 用于 TTL 清理。"""
        def _do() -> dict:
            try:
                col = self._get(collection)
                return col.get(where=where, include=include or ["metadatas"])
            except Exception as exc:  # collection 缺失时视为空
                log.debug("Chroma get skipped for %s: %s", collection, exc)
                return {"ids": [], "metadatas": []}
        return await asyncio.to_thread(_do)

    async def delete_ids(self, collection: str, ids: list[str]) -> None:
        """删除特定的文档 id（TTL 清理）。"""
        if not ids:
            return
        def _do() -> None:
            try:
                col = self._get(collection)
                col.delete(ids=ids)
            except Exception as exc:
                log.debug("Chroma delete_ids skipped for %s: %s", collection, exc)
        await asyncio.to_thread(_do)

    async def count(self, collection: str, where: Optional[dict] = None) -> int:
        """返回文档数量（可选带过滤条件）。"""
        def _do() -> int:
            try:
                col = self._get(collection)
                return col.count() if where is None else len(
                    col.get(where=where, include=[])["ids"]
                )
            except Exception:
                return 0
        return await asyncio.to_thread(_do)

    def heartbeat(self) -> bool:
        """同步的存活探测（可选的 /health 集成）。"""
        try:
            self.client.heartbeat()
            return True
        except Exception as exc:  # pragma: no cover - depends on transport
            log.debug("Chroma heartbeat failed: %s", exc)
            return False
