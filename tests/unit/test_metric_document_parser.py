"""业务指标文件解析的安全与格式测试。"""

import io

import pytest

from api.metrics.document_parser import (
    DocumentParseError,
    UnsupportedDocumentType,
    parse_business_document,
    safe_filename,
)


pytestmark = pytest.mark.unit


def test_safe_filename_removes_paths():
    assert safe_filename("../../指标字典.md") == "指标字典.md"


def test_parse_markdown_and_csv():
    name, markdown = parse_business_document(
        "metrics.md",
        "## 日活\n按登录用户去重".encode(),
        max_extracted_chars=1000,
        max_archive_bytes=1000,
    )
    assert name == "metrics.md"
    assert "日活" in markdown

    _, csv_text = parse_business_document(
        "metrics.csv",
        "指标,口径\n日活,登录".encode(),
        max_extracted_chars=1000,
        max_archive_bytes=1000,
    )
    assert "指标 | 口径" in csv_text


def test_parser_rejects_unknown_empty_and_oversized_documents():
    with pytest.raises(UnsupportedDocumentType):
        parse_business_document(
            "metrics.exe", b"x", max_extracted_chars=10, max_archive_bytes=10,
        )
    with pytest.raises(DocumentParseError, match="no extractable text"):
        parse_business_document(
            "metrics.txt", b"   ", max_extracted_chars=10, max_archive_bytes=10,
        )
    with pytest.raises(DocumentParseError, match="exceeds"):
        parse_business_document(
            "metrics.txt", b"too long", max_extracted_chars=3, max_archive_bytes=10,
        )


def test_parse_docx_and_xlsx_documents():
    from docx import Document
    from openpyxl import Workbook

    docx_buffer = io.BytesIO()
    document = Document()
    document.add_heading("日活", level=2)
    document.add_paragraph("按登录用户去重")
    document.save(docx_buffer)
    _, docx_text = parse_business_document(
        "metrics.docx", docx_buffer.getvalue(),
        max_extracted_chars=10_000, max_archive_bytes=10_000_000,
    )
    assert "日活" in docx_text

    xlsx_buffer = io.BytesIO()
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = "指标字典"
    worksheet.append(["指标", "口径"])
    worksheet.append(["日活", "登录"])
    workbook.save(xlsx_buffer)
    _, xlsx_text = parse_business_document(
        "metrics.xlsx", xlsx_buffer.getvalue(),
        max_extracted_chars=10_000, max_archive_bytes=10_000_000,
    )
    assert "指标 | 口径" in xlsx_text
