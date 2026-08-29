"""安全地把业务指标文件转换为指标提取器可消费的纯文本。"""

from __future__ import annotations

import csv
import io
import zipfile
from pathlib import Path


SUPPORTED_EXTENSIONS = frozenset({".md", ".txt", ".csv", ".pdf", ".docx", ".xlsx"})


class DocumentParseError(ValueError):
    """文件内容无法被安全解析。"""


class UnsupportedDocumentType(DocumentParseError):
    """文件扩展名不在首版支持范围内。"""


def safe_filename(filename: str) -> str:
    """去除路径信息与控制字符，返回可安全展示的文件名。"""
    cleaned = Path(str(filename or "").replace("\x00", "")).name.strip()
    if not cleaned or cleaned in {".", ".."}:
        raise DocumentParseError("A valid filename is required")
    return "".join(ch for ch in cleaned if ch >= " " or ch == "\t")[:255]


def _decode_text(data: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise DocumentParseError("Text file must be UTF-8 or GB18030 encoded")


def _check_office_archive(data: bytes, max_uncompressed_bytes: int) -> None:
    """在交给 Office 解析器前拒绝可疑 ZIP 炸弹。"""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
            if len(entries) > 10_000:
                raise DocumentParseError("Office document contains too many entries")
            total = sum(entry.file_size for entry in entries)
            if total > max_uncompressed_bytes:
                raise DocumentParseError("Office document expands beyond the safety limit")
    except zipfile.BadZipFile as exc:
        raise DocumentParseError("Office document is not a valid archive") from exc


def _parse_csv(data: bytes) -> str:
    source = io.StringIO(_decode_text(data))
    rows = []
    for row in csv.reader(source):
        rows.append(" | ".join(cell.strip() for cell in row))
    return "\n".join(rows)


def _parse_pdf(data: bytes) -> str:
    try:
        from pypdf import PdfReader  # pylint: disable=import-outside-toplevel
    except ImportError as exc:  # pragma: no cover - installation guard
        raise DocumentParseError("PDF support is not installed") from exc
    try:
        reader = PdfReader(io.BytesIO(data))
        return "\n\n".join((page.extract_text() or "").strip() for page in reader.pages)
    except Exception as exc:  # pylint: disable=broad-exception-caught
        raise DocumentParseError("PDF document could not be parsed") from exc


def _parse_docx(data: bytes, archive_limit: int) -> str:
    _check_office_archive(data, archive_limit)
    try:
        from docx import Document  # pylint: disable=import-outside-toplevel
    except ImportError as exc:  # pragma: no cover - installation guard
        raise DocumentParseError("DOCX support is not installed") from exc
    try:
        document = Document(io.BytesIO(data))
        lines = [paragraph.text.strip() for paragraph in document.paragraphs]
        for table in document.tables:
            for row in table.rows:
                lines.append(" | ".join(cell.text.strip() for cell in row.cells))
        return "\n".join(line for line in lines if line)
    except Exception as exc:  # pylint: disable=broad-exception-caught
        raise DocumentParseError("DOCX document could not be parsed") from exc


def _parse_xlsx(data: bytes, archive_limit: int) -> str:
    _check_office_archive(data, archive_limit)
    try:
        from openpyxl import load_workbook  # pylint: disable=import-outside-toplevel
    except ImportError as exc:  # pragma: no cover - installation guard
        raise DocumentParseError("XLSX support is not installed") from exc
    try:
        workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        lines: list[str] = []
        for sheet in workbook.worksheets:
            lines.append(f"## Sheet: {sheet.title}")
            for row in sheet.iter_rows(values_only=True):
                values = ["" if value is None else str(value).strip() for value in row]
                if any(values):
                    lines.append(" | ".join(values))
        workbook.close()
        return "\n".join(lines)
    except Exception as exc:  # pylint: disable=broad-exception-caught
        raise DocumentParseError("XLSX document could not be parsed") from exc


def parse_business_document(
    filename: str,
    data: bytes,
    *,
    max_extracted_chars: int,
    max_archive_bytes: int,
) -> tuple[str, str]:
    """返回 ``(安全文件名, 提取文本)``，并执行大小与内容校验。"""
    name = safe_filename(filename)
    extension = Path(name).suffix.lower()
    if extension not in SUPPORTED_EXTENSIONS:
        supported = ", ".join(sorted(SUPPORTED_EXTENSIONS))
        raise UnsupportedDocumentType(f"Unsupported file type; supported: {supported}")

    if extension in {".md", ".txt"}:
        text = _decode_text(data)
    elif extension == ".csv":
        text = _parse_csv(data)
    elif extension == ".pdf":
        text = _parse_pdf(data)
    elif extension == ".docx":
        text = _parse_docx(data, max_archive_bytes)
    else:
        text = _parse_xlsx(data, max_archive_bytes)

    text = text.replace("\x00", "").strip()
    if not text:
        raise DocumentParseError("Document contains no extractable text")
    if len(text) > max_extracted_chars:
        raise DocumentParseError("Extracted document text exceeds the configured limit")
    return name, text
