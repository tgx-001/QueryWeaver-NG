"""文档分块 + 离线 LLM 指标实体提取（见 docs/11-metrics-layer.md）。

提取仅在导入时发生一次 (K2)；检索过程零 LLM 参与。默认情况下分块基于
markdown 标题 (K6)，纯文本则回退到以空行为分段边界。
"""

import json
import logging
import re
from typing import List, Optional

from api.agents.utils import run_completion
from api.config import Config
from api.metrics.models import Metric

log = logging.getLogger(__name__)

_HEADER_RE = re.compile(r"^#{1,6}\s+", re.MULTILINE)


def chunk_document(text: str, max_chunk_chars: int = 4000) -> List[str]:
    """将 *text* 拆分为语义相关的分块。

    优先使用 markdown 标题作为分块边界（每个标题章节对应一个指标定义）；
    当不存在标题时，回退到以空行为分界的段落。
    """
    if not text or not text.strip():
        return []

    # 按标题切分（将标题保留在其所属的章节中）
    if _HEADER_RE.search(text):
        positions = [m.start() for m in _HEADER_RE.finditer(text)]
        chunks = []
        for i, start in enumerate(positions):
            end = positions[i + 1] if i + 1 < len(positions) else len(text)
            chunk = text[start:end].strip()
            if chunk:
                chunks.append(chunk)
        return _enforce_max(chunks, max_chunk_chars)

    # 回退方案：按空行分段
    chunks = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    return _enforce_max(chunks, max_chunk_chars)


def _enforce_max(chunks: List[str], max_chars: int) -> List[str]:
    """若任一分块超过 ``max_chars``，对其进行硬切分。"""
    out: List[str] = []
    for chunk in chunks:
        while len(chunk) > max_chars:
            out.append(chunk[:max_chars])
            chunk = chunk[max_chars:]
        if chunk:
            out.append(chunk)
    return out


def _parse_metrics_json(content: str) -> List[Metric]:
    """将 LLM 提取响应解析为 Metric 对象；解析失败时返回空。"""
    text = (content or "").strip()
    # 去掉 markdown 代码块围栏（如果存在）
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)

    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        # 回退方案：提取第一个匹配的花括号对内的 JSON 对象
        start, end = text.find("{"), text.rfind("}")
        if start == -1 or end == -1:
            return []
        try:
            data = json.loads(text[start:end + 1])
        except json.JSONDecodeError:
            return []

    metrics_raw = data.get("metrics", []) if isinstance(data, dict) else []
    metrics: List[Metric] = []
    for item in metrics_raw:
        if not isinstance(item, dict) or not item.get("name"):
            continue
        try:
            metrics.append(Metric(**item))
        except Exception as exc:  # pylint: disable=broad-exception-caught
            log.warning("Skipping malformed metric entry: %s", exc)
    return metrics


async def extract_metrics(
    text: str,
    custom_model: Optional[str] = None,
    custom_api_key: Optional[str] = None,
) -> List[Metric]:
    """对 *text* 分块，并通过一次性的 LLM 调用提取指标实体。"""
    chunks = chunk_document(text)
    if not chunks:
        return []

    metrics: List[Metric] = []
    for chunk in chunks:
        try:
            content = await run_completion(
                [
                    {
                        "role": "user",
                        "content": Config.METRIC_EXTRACTION_PROMPT.format(chunk=chunk),
                    }
                ],
                custom_model,
                custom_api_key,
                temperature=0,
            )
            metrics.extend(_parse_metrics_json(content))
        except Exception as exc:  # pylint: disable=broad-exception-caught
            log.warning("Metric extraction failed for a chunk (%s); skipping", exc)

    # 按名称去重，保留首次出现的记录
    seen = set()
    deduped: List[Metric] = []
    for metric in metrics:
        if metric.name in seen:
            continue
        seen.add(metric.name)
        deduped.append(metric)
    return deduped
