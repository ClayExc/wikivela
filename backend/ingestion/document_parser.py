"""多格式文档统一解析器（Markdown / UTF-8 TXT / 可提取文字 PDF / DOCX）。

所有格式输出统一的 ``ParsedDocument`` 与 ``ParsedChunk`` 模型，确保下游规则提取、
向量编码、混合检索、问答引用和原文预览共享同一套数据契约：
- ``.md``：章节标题路径 + 1-based 原文行号 + Markdown 表格保真；
- ``.txt``：严格 UTF-8 校验 + 按空行段落切分 + 行号与段落号定位；
- ``.pdf``：逐页提取文字并保留 1-based 页码；若全文无有效文字（疑似扫描图片件），
  显式抛错禁止把空索引标为可用；
- ``.docx``：按文档正文真实顺序提取标题、段落与 Word 表格（转为 Markdown 表格保留列结构），
  保留 1-based 段落号定位。
"""

from __future__ import annotations

import io
import re
import uuid
from pathlib import Path
from typing import Any

from docx import Document as DocxDocument
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.table import Table
from docx.text.paragraph import Paragraph
from pypdf import PdfReader

from backend.ingestion.enterprise_parsers import (
    ocr_extract_pages,
    parse_csv_document,
    parse_html_document,
    parse_pptx_document,
    parse_xlsx_document,
)
from backend.ingestion.multimodal_parser import (
    IMAGE_EXTENSIONS,
    enrich_document_with_embedded_images,
    parse_image_document,
)
from backend.ingestion.markdown_parser import (
    MarkdownParseError,
    ParsedChunk,
    ParsedDocument,
    ParsedMetadata,
    build_summary,
    parse_iso_date,
    parse_markdown_document,
)

# 兼容统一异常命名
DocumentParseError = MarkdownParseError

_MIN_PDF_TEXT_CHARS = 8


def _build_common_metadata(
    *,
    filename: str,
    overrides: dict[str, Any],
    fallback_policy_code: str | None,
    location_unit: str,
    default_title: str | None = None,
    chunks: list[ParsedChunk],
) -> ParsedMetadata:
    effective_from = parse_iso_date(
        overrides.get("effective_from"), field_name="effective_from"
    )
    effective_to = parse_iso_date(
        overrides.get("effective_to"), field_name="effective_to"
    )
    if effective_from and effective_to and effective_to < effective_from:
        raise DocumentParseError(
            f"生效区间无效：失效日期 {effective_to} 早于生效日期 {effective_from}"
        )

    stem = Path(filename).stem
    title = str(overrides.get("title") or default_title or stem).strip()
    explicit_code = str(overrides.get("policy_code") or "").strip()
    policy_code = (
        explicit_code
        or fallback_policy_code
        or f"DOC-{uuid.uuid4().hex[:8].upper()}"
    )
    version_label = str(overrides.get("version_label") or "v1.0").strip()
    date_basis = str(overrides.get("date_basis") or "申请日").strip()
    category = str(overrides.get("category") or "通用资料").strip()

    return ParsedMetadata(
        policy_code=policy_code,
        title=title,
        version_label=version_label,
        effective_from=effective_from,
        effective_to=effective_to,
        date_basis=date_basis,
        category=category,
        has_explicit_policy_code=bool(explicit_code),
        location_unit=location_unit,
        summary=build_summary(chunks),
    )


def _split_long_block(text: str, max_chars: int = 650) -> list[str]:
    stripped = text.strip()
    if len(stripped) <= max_chars:
        return [stripped]
    # 优先按句末标点与换行切分，避免硬截断句子
    pieces = re.split(r"(?<=[。！？；\n])", stripped)
    out: list[str] = []
    buf = ""
    for piece in pieces:
        if not piece:
            continue
        if len(buf) + len(piece) > max_chars and buf.strip():
            out.append(buf.strip())
            buf = piece
        else:
            buf += piece
    if buf.strip():
        out.append(buf.strip())
    return out or [stripped]


def parse_txt_document(
    raw_bytes: bytes,
    *,
    filename: str,
    overrides: dict[str, Any] | None = None,
    fallback_policy_code: str | None = None,
) -> ParsedDocument:
    """解析 UTF-8 纯文本，保留精确行号与段落号。"""

    overrides = overrides or {}
    if not raw_bytes or not raw_bytes.strip():
        raise DocumentParseError("TXT 文档内容为空，无法建立索引")
    try:
        raw_text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise DocumentParseError("TXT 文件不是合法 UTF-8 编码，请另存为 UTF-8 后重试") from exc

    normalized = raw_text.replace("\r\n", "\n").replace("\r", "\n")
    full_lines = normalized.split("\n")

    # 按空行切分为带 1-based 行号的段落
    paragraphs: list[dict[str, Any]] = []
    cur_lines: list[tuple[int, str]] = []
    for idx, ln in enumerate(full_lines, start=1):
        if ln.strip():
            cur_lines.append((idx, ln))
        elif cur_lines:
            paragraphs.append(
                {
                    "p_no": len(paragraphs) + 1,
                    "line_start": cur_lines[0][0],
                    "line_end": cur_lines[-1][0],
                    "text": "\n".join(x[1] for x in cur_lines).strip(),
                }
            )
            cur_lines = []
    if cur_lines:
        paragraphs.append(
            {
                "p_no": len(paragraphs) + 1,
                "line_start": cur_lines[0][0],
                "line_end": cur_lines[-1][0],
                "text": "\n".join(x[1] for x in cur_lines).strip(),
            }
        )

    if not paragraphs:
        raise DocumentParseError("TXT 文档未检测到可读文字段落")

    # 合并过短段落为 ~650 字以内的可读块，保留精确起止行号与段落号
    chunks: list[ParsedChunk] = []
    stem = Path(filename).stem
    title = str(overrides.get("title") or stem).strip()

    group: list[dict[str, Any]] = []
    group_len = 0

    def flush_group() -> None:
        nonlocal group, group_len
        if not group:
            return
        p_start = group[0]["p_no"]
        p_end = group[-1]["p_no"]
        l_start = group[0]["line_start"]
        l_end = group[-1]["line_end"]
        combined = "\n\n".join(item["text"] for item in group)
        loc_label = f"第 {p_start} 段" if p_start == p_end else f"第 {p_start}-{p_end} 段"
        for part in _split_long_block(combined):
            chunks.append(
                ParsedChunk(
                    chunk_id=f"chk_{uuid.uuid4().hex[:14]}",
                    chunk_index=len(chunks),
                    clause_code=loc_label,
                    section_path=f"{title} > {loc_label}",
                    heading=loc_label,
                    content=part,
                    parent_content=combined,
                    line_start=l_start,
                    line_end=l_end,
                    paragraph_start=p_start,
                    paragraph_end=p_end,
                )
            )
        group = []
        group_len = 0

    for para in paragraphs:
        text_len = len(para["text"])
        if group and group_len + text_len > 600:
            flush_group()
        group.append(para)
        group_len += text_len
    flush_group()

    metadata = _build_common_metadata(
        filename=filename,
        overrides=overrides,
        fallback_policy_code=fallback_policy_code,
        location_unit="paragraph",
        default_title=title,
        chunks=chunks,
    )
    return ParsedDocument(metadata=metadata, chunks=chunks, raw_lines=full_lines)


def parse_pdf_document(
    raw_bytes: bytes,
    *,
    filename: str,
    overrides: dict[str, Any] | None = None,
    fallback_policy_code: str | None = None,
) -> ParsedDocument:
    """解析可提取文字型 PDF，保留 1-based 页码；扫描图片型 PDF 显式拒绝。"""

    overrides = overrides or {}
    if not raw_bytes:
        raise DocumentParseError("PDF 文件为空，无法解析")
    try:
        reader = PdfReader(io.BytesIO(raw_bytes))
    except Exception as exc:
        raise DocumentParseError(f"PDF 文件损坏或格式不合法，无法读取：{exc}") from exc

    if reader.is_encrypted:
        try:
            decrypted = reader.decrypt("")
            if not decrypted:
                raise DocumentParseError("PDF 文件已加密保护，无法提取文字")
        except DocumentParseError:
            raise
        except Exception as exc:
            raise DocumentParseError("PDF 文件已加密保护，无法提取文字") from exc

    if len(reader.pages) == 0:
        raise DocumentParseError("PDF 文件不包含任何页面")

    stem = Path(filename).stem
    pdf_title = ""
    try:
        if reader.metadata and reader.metadata.title:
            pdf_title = str(reader.metadata.title).strip()
    except Exception:
        pdf_title = ""
    title = str(overrides.get("title") or pdf_title or stem).strip()

    page_entries: list[tuple[int, str]] = []
    total_meaningful_chars = 0
    for page_no, page in enumerate(reader.pages, start=1):
        try:
            extracted = (page.extract_text() or "").strip()
        except Exception:
            extracted = ""
        cleaned = re.sub(r"[ \t]+\n", "\n", extracted)
        cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
        meaningful = re.sub(r"\s+", "", cleaned)
        if meaningful:
            total_meaningful_chars += len(meaningful)
            page_entries.append((page_no, cleaned))

    if not page_entries or total_meaningful_chars < _MIN_PDF_TEXT_CHARS:
        ocr_pages = ocr_extract_pages(raw_bytes, filename=filename)
        if ocr_pages:
            page_entries = ocr_pages
            total_meaningful_chars = sum(
                len(re.sub(r"\s+", "", txt)) for _, txt in ocr_pages
            )
    if not page_entries or total_meaningful_chars < _MIN_PDF_TEXT_CHARS:
        raise DocumentParseError(
            "该 PDF 未检测到可提取文字（疑似扫描图片型 PDF）；"
            "当前版本暂不支持 OCR，已中止入库（不会将空索引标为可用），"
            "请上传可复制文字的 PDF 或转换为 Markdown / DOCX / TXT 后重试。"
        )

    chunks: list[ParsedChunk] = []
    for page_no, page_text in page_entries:
        loc_label = f"第 {page_no} 页"
        for part in _split_long_block(page_text, max_chars=700):
            chunks.append(
                ParsedChunk(
                    chunk_id=f"chk_{uuid.uuid4().hex[:14]}",
                    chunk_index=len(chunks),
                    clause_code=loc_label,
                    section_path=f"{title} > {loc_label}",
                    heading=loc_label,
                    content=part,
                    parent_content=page_text,
                    line_start=page_no,
                    line_end=page_no,
                    page_number=page_no,
                )
            )

    metadata = _build_common_metadata(
        filename=filename,
        overrides=overrides,
        fallback_policy_code=fallback_policy_code,
        location_unit="page",
        default_title=title,
        chunks=chunks,
    )
    return ParsedDocument(metadata=metadata, chunks=chunks, raw_lines=[])


def _table_to_markdown(table: Table) -> str:
    rows: list[list[str]] = []
    for row in table.rows:
        cells = [
            re.sub(r"\s+", " ", cell.text.strip()).replace("|", "\\|")
            for cell in row.cells
        ]
        if any(cells):
            rows.append(cells)
    if not rows:
        return ""
    col_count = max(len(r) for r in rows)
    normalized = [r + [""] * (col_count - len(r)) for r in rows]
    lines = [
        "| " + " | ".join(normalized[0]) + " |",
        "| " + " | ".join(["---"] * col_count) + " |",
    ]
    for r in normalized[1:]:
        lines.append("| " + " | ".join(r) + " |")
    return "\n".join(lines)


def _docx_heading_level(style_name: str | None) -> int | None:
    if not style_name:
        return None
    m = re.match(r"^(?:Heading|标题)\s*(\d)$", style_name.strip(), re.IGNORECASE)
    if m:
        return int(m.group(1))
    return None


def parse_docx_document(
    raw_bytes: bytes,
    *,
    filename: str,
    overrides: dict[str, Any] | None = None,
    fallback_policy_code: str | None = None,
) -> ParsedDocument:
    """解析 DOCX 正文段落、标题层级与表格，保留 1-based 段落定位。"""

    overrides = overrides or {}
    if not raw_bytes:
        raise DocumentParseError("DOCX 文件为空，无法解析")
    try:
        doc = DocxDocument(io.BytesIO(raw_bytes))
    except Exception as exc:
        raise DocumentParseError(f"DOCX 文件损坏或格式不合法：{exc}") from exc

    stem = Path(filename).stem
    first_heading: str | None = None
    blocks: list[dict[str, Any]] = []
    para_counter = 0

    for child in doc.element.body.iterchildren():
        if isinstance(child, CT_P):
            p = Paragraph(child, doc)
            text = p.text.strip()
            if not text:
                continue
            para_counter += 1
            level = _docx_heading_level(p.style.name if p.style else None)
            if level == 1 and first_heading is None:
                first_heading = text
            blocks.append(
                {
                    "kind": "heading" if level else "paragraph",
                    "level": level,
                    "p_no": para_counter,
                    "text": text,
                }
            )
        elif isinstance(child, CT_Tbl):
            tbl = Table(child, doc)
            md_tbl = _table_to_markdown(tbl)
            if not md_tbl:
                continue
            para_counter += 1
            blocks.append(
                {
                    "kind": "table",
                    "level": None,
                    "p_no": para_counter,
                    "text": md_tbl,
                }
            )

    if not blocks:
        raise DocumentParseError("DOCX 文档未检测到可读文字或表格内容，无法建立索引")

    title = str(overrides.get("title") or first_heading or stem).strip()

    # 按标题或段落组切分，保留精确 1-based 段落范围
    chunks: list[ParsedChunk] = []
    heading_stack: list[tuple[int, str]] = []
    current_heading = title
    current_path = title
    buf_blocks: list[dict[str, Any]] = []
    buf_chars = 0

    def flush_blocks() -> None:
        nonlocal buf_blocks, buf_chars
        if not buf_blocks:
            return
        p_start = buf_blocks[0]["p_no"]
        p_end = buf_blocks[-1]["p_no"]
        combined = "\n\n".join(b["text"] for b in buf_blocks)
        loc_label = f"第 {p_start} 段" if p_start == p_end else f"第 {p_start}-{p_end} 段"
        sec_path = (
            f"{current_path} · {loc_label}"
            if current_path and current_path != loc_label
            else loc_label
        )
        for part in _split_long_block(combined, max_chars=700):
            chunks.append(
                ParsedChunk(
                    chunk_id=f"chk_{uuid.uuid4().hex[:14]}",
                    chunk_index=len(chunks),
                    clause_code=loc_label,
                    section_path=sec_path,
                    heading=current_heading,
                    content=part,
                    parent_content=combined,
                    line_start=p_start,
                    line_end=p_end,
                    paragraph_start=p_start,
                    paragraph_end=p_end,
                )
            )
        buf_blocks = []
        buf_chars = 0

    for blk in blocks:
        if blk["kind"] == "heading":
            flush_blocks()
            lvl = blk["level"] or 2
            while heading_stack and heading_stack[-1][0] >= lvl:
                heading_stack.pop()
            heading_stack.append((lvl, blk["text"]))
            current_heading = blk["text"]
            path_parts = [h for _, h in heading_stack]
            current_path = " > ".join(path_parts)
            continue
        if buf_blocks and (buf_chars + len(blk["text"]) > 650 or blk["kind"] == "table"):
            flush_blocks()
        buf_blocks.append(blk)
        buf_chars += len(blk["text"])
        if blk["kind"] == "table":
            flush_blocks()
    flush_blocks()

    # 若整个文档只有标题行而无正文，也作为一段保留而不误判为空
    if not chunks:
        full_heading_text = "\n".join(b["text"] for b in blocks)
        chunks.append(
            ParsedChunk(
                chunk_id=f"chk_{uuid.uuid4().hex[:14]}",
                chunk_index=0,
                clause_code="第 1 段",
                section_path=title,
                heading=title,
                content=full_heading_text,
                parent_content=full_heading_text,
                line_start=1,
                line_end=len(blocks),
                paragraph_start=1,
                paragraph_end=len(blocks),
            )
        )

    metadata = _build_common_metadata(
        filename=filename,
        overrides=overrides,
        fallback_policy_code=fallback_policy_code,
        location_unit="paragraph",
        default_title=title,
        chunks=chunks,
    )
    return ParsedDocument(metadata=metadata, chunks=chunks, raw_lines=[])


def parse_document_by_format(
    raw_bytes: bytes,
    *,
    filename: str,
    file_format: str,
    overrides: dict[str, Any] | None = None,
    fallback_policy_code: str | None = None,
) -> ParsedDocument:
    """按扩展名分派到对应格式解析器，统一产出 ParsedDocument。"""

    fmt = file_format.lower().lstrip(".")
    if fmt == "md":
        return parse_markdown_document(
            raw_bytes,
            filename=filename,
            overrides=overrides,
            fallback_policy_code=fallback_policy_code,
        )
    if fmt == "txt":
        return parse_txt_document(
            raw_bytes,
            filename=filename,
            overrides=overrides,
            fallback_policy_code=fallback_policy_code,
        )
    if fmt == "pdf":
        doc = parse_pdf_document(
            raw_bytes,
            filename=filename,
            overrides=overrides,
            fallback_policy_code=fallback_policy_code,
        )
        return enrich_document_with_embedded_images(doc, raw_bytes=raw_bytes, file_format="pdf")
    if fmt == "docx":
        doc = parse_docx_document(
            raw_bytes,
            filename=filename,
            overrides=overrides,
            fallback_policy_code=fallback_policy_code,
        )
        return enrich_document_with_embedded_images(doc, raw_bytes=raw_bytes, file_format="docx")
    if fmt == "xlsx":
        return parse_xlsx_document(
            raw_bytes,
            filename=filename,
            overrides=overrides,
            fallback_policy_code=fallback_policy_code,
        )
    if fmt == "pptx":
        doc = parse_pptx_document(
            raw_bytes,
            filename=filename,
            overrides=overrides,
            fallback_policy_code=fallback_policy_code,
        )
        return enrich_document_with_embedded_images(doc, raw_bytes=raw_bytes, file_format="pptx")
    if fmt == "csv":
        return parse_csv_document(
            raw_bytes,
            filename=filename,
            overrides=overrides,
            fallback_policy_code=fallback_policy_code,
        )
    if fmt in {"html", "htm"}:
        return parse_html_document(
            raw_bytes,
            filename=filename,
            overrides=overrides,
            fallback_policy_code=fallback_policy_code,
        )
    if fmt in IMAGE_EXTENSIONS:
        return parse_image_document(
            raw_bytes,
            filename=filename,
            overrides=overrides,
            fallback_policy_code=fallback_policy_code,
        )
    raise DocumentParseError(f"暂不支持的文档格式: .{fmt}")
