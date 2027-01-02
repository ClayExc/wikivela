"""企业级扩展文档解析器：Excel (.xlsx)、PowerPoint (.pptx)、CSV (.csv)、HTML (.html/.htm) 与可插拔外部 OCR 适配器。

所有解析器统一产出 `ParsedDocument` / `ParsedChunk`，保留精准位置语义：
- `.xlsx`：多工作表逐表切块，首行表头保留为 Markdown 表格，定位格式为 `工作表「xxx」第 A-B 行`；
- `.pptx`：逐页提取标题、正文框、嵌入表格与演讲者备注，定位格式为 `第 N 页幻灯片`（`page_number=N`）；
- `.csv`：自动探测 UTF-8 / UTF-8-BOM / GBK 编码并转换为保真 Markdown 表格块，保留行号区间；
- `.html/.htm`：剔除 script/style/nav，按标题与段落/表格提取可读文本；
- 可插拔 OCR 服务（`WIKIVELA_OCR_ENDPOINT`）：扫描件 PDF 抽取无文字时自动转交企业内网 OCR（如 MinerU / PaddleOCR / Docling HTTP 接口），未配置时保持原有诚实拒收提示。
"""

from __future__ import annotations

import csv
import io
import os
import re
import uuid
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import httpx
from openpyxl import load_workbook
from pptx import Presentation

from backend.ingestion.markdown_parser import (
    MarkdownParseError,
    ParsedChunk,
    ParsedDocument,
    ParsedMetadata,
    build_summary,
    parse_iso_date,
)

EnterpriseParseError = MarkdownParseError


def _escape_md_cell(value: Any) -> str:
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value)).replace("|", "\\|").strip()


def _build_metadata(
    *,
    filename: str,
    overrides: dict[str, Any],
    fallback_policy_code: str | None,
    location_unit: str,
    default_title: str | None,
    chunks: list[ParsedChunk],
) -> ParsedMetadata:
    effective_from = parse_iso_date(overrides.get("effective_from"), field_name="effective_from")
    effective_to = parse_iso_date(overrides.get("effective_to"), field_name="effective_to")
    if effective_from and effective_to and effective_to < effective_from:
        raise EnterpriseParseError(f"生效区间无效：{effective_to} 早于 {effective_from}")
    stem = Path(filename).stem
    title = str(overrides.get("title") or default_title or stem).strip()
    explicit_code = str(overrides.get("policy_code") or "").strip()
    policy_code = explicit_code or fallback_policy_code or f"DOC-{uuid.uuid4().hex[:8].upper()}"
    return ParsedMetadata(
        policy_code=policy_code,
        title=title,
        version_label=str(overrides.get("version_label") or "v1.0").strip(),
        effective_from=effective_from,
        effective_to=effective_to,
        date_basis=str(overrides.get("date_basis") or "申请日").strip(),
        category=str(overrides.get("category") or "通用资料").strip(),
        has_explicit_policy_code=bool(explicit_code),
        location_unit=location_unit,
        summary=build_summary(chunks),
    )


def _rows_to_markdown_table(headers: list[str], rows: list[list[str]]) -> str:
    width = max(len(headers), max((len(r) for r in rows), default=0))
    if width == 0:
        return ""
    norm_headers = [headers[i] if i < len(headers) and headers[i] else f"列{i + 1}" for i in range(width)]
    lines = [
        "| " + " | ".join(norm_headers) + " |",
        "| " + " | ".join(["---"] * width) + " |",
    ]
    for r in rows:
        padded = [r[i] if i < len(r) else "" for i in range(width)]
        lines.append("| " + " | ".join(padded) + " |")
    return "\n".join(lines)


def parse_xlsx_document(
    raw_bytes: bytes,
    *,
    filename: str,
    overrides: dict[str, Any] | None = None,
    fallback_policy_code: str | None = None,
) -> ParsedDocument:
    """解析 Excel (.xlsx)，按工作表和行批生成带表头保真的 Markdown 表格分块。"""
    overrides = overrides or {}
    try:
        wb = load_workbook(io.BytesIO(raw_bytes), read_only=True, data_only=True)
    except Exception as exc:
        raise EnterpriseParseError(f"无法读取 Excel 文件（请确认是标准 .xlsx 格式）：{exc}") from exc

    stem = Path(filename).stem
    title = str(overrides.get("title") or stem).strip()
    chunks: list[ParsedChunk] = []
    rows_per_chunk = 18

    try:
        for sheet_idx, sheet_name in enumerate(wb.sheetnames, start=1):
            ws = wb[sheet_name]
            non_empty_rows: list[tuple[int, list[str]]] = []
            for row_num, row_vals in enumerate(ws.iter_rows(values_only=True), start=1):
                cells = [_escape_md_cell(c) for c in row_vals]
                # 去掉尾部空列
                while cells and not cells[-1]:
                    cells.pop()
                if any(cells):
                    non_empty_rows.append((row_num, cells))
            if not non_empty_rows:
                continue

            from backend.research.table_parser import (
                extract_table_metadata,
                format_table_meta_annotation,
                merge_multilevel_headers,
            )

            # 识别顶部单位说明行与尾部脚注行，避免混入数据行并确保每个拆表分块均保留
            leading_notes: list[str] = []
            trailing_notes: list[str] = []
            body_rows = list(non_empty_rows)
            while len(body_rows) > 1:
                first_cells = [c for c in body_rows[0][1] if c]
                if len(first_cells) == 1 and re.search(r"(?:单位|口径|货币|金额)", first_cells[0]):
                    leading_notes.append(first_cells[0])
                    body_rows.pop(0)
                else:
                    break
            while len(body_rows) > 1:
                last_cells = [c for c in body_rows[-1][1] if c]
                if len(last_cells) == 1 and re.match(r"^(?:注\s*[0-9一二三四五六七八九十]*[:：.]|脚注[:：]|口径说明[:：]|\*)", last_cells[0]):
                    trailing_notes.insert(0, last_cells[0])
                    body_rows.pop()
                else:
                    break

            header_row_num = body_rows[0][0]
            headers, data_start = merge_multilevel_headers([r for _, r in body_rows[:2]])
            data_rows = body_rows[data_start:] if len(body_rows) > data_start else []
            sheet_surrounding = "\n".join([sheet_name, *leading_notes, *trailing_notes])
            if not data_rows:
                md = f"### 工作表：{sheet_name}\n\n" + " | ".join(headers)
                if leading_notes or trailing_notes:
                    md += "\n\n" + "\n".join([*leading_notes, *trailing_notes])
                chunks.append(
                    ParsedChunk(
                        chunk_id=f"chk_{uuid.uuid4().hex[:14]}",
                        chunk_index=len(chunks),
                        clause_code=f"工作表「{sheet_name}」第 {header_row_num} 行",
                        section_path=f"{title} > {sheet_name}",
                        heading=sheet_name,
                        content=md,
                        parent_content=md,
                        line_start=header_row_num,
                        line_end=header_row_num,
                        page_number=sheet_idx,
                    )
                )
                continue

            for offset in range(0, len(data_rows), rows_per_chunk):
                batch = data_rows[offset : offset + rows_per_chunk]
                start_row = batch[0][0]
                end_row = batch[-1][0]
                table_md = _rows_to_markdown_table(headers, [r for _, r in batch])
                t_meta = extract_table_metadata(table_md, surrounding_text=sheet_surrounding)
                t_annot = format_table_meta_annotation(t_meta)
                body = f"### 工作表：{sheet_name}（第 {start_row}-{end_row} 行）\n\n{table_md}"
                if t_annot:
                    body = f"{body}\n\n{t_annot}"
                chunks.append(
                    ParsedChunk(
                        chunk_id=f"chk_{uuid.uuid4().hex[:14]}",
                        chunk_index=len(chunks),
                        clause_code=f"工作表「{sheet_name}」第 {start_row}-{end_row} 行",
                        section_path=f"{title} > {sheet_name}",
                        heading=sheet_name,
                        content=body,
                        parent_content=body,
                        line_start=start_row,
                        line_end=end_row,
                        page_number=sheet_idx,
                    )
                )
    finally:
        wb.close()

    if not chunks:
        raise EnterpriseParseError("该 Excel 工作簿中未检测到有效单元格内容")

    meta = _build_metadata(
        filename=filename,
        overrides=overrides,
        fallback_policy_code=fallback_policy_code,
        location_unit="line",
        default_title=title,
        chunks=chunks,
    )
    return ParsedDocument(metadata=meta, chunks=chunks, raw_lines=[])


def parse_pptx_document(
    raw_bytes: bytes,
    *,
    filename: str,
    overrides: dict[str, Any] | None = None,
    fallback_policy_code: str | None = None,
) -> ParsedDocument:
    """解析 PowerPoint (.pptx)，逐页保留标题、正文、嵌入表格与演讲者备注。"""
    overrides = overrides or {}
    try:
        prs = Presentation(io.BytesIO(raw_bytes))
    except Exception as exc:
        raise EnterpriseParseError(f"无法读取 PPTX 文件（请确认是标准 .pptx 格式）：{exc}") from exc

    stem = Path(filename).stem
    first_slide_title = ""
    chunks: list[ParsedChunk] = []

    for slide_num, slide in enumerate(prs.slides, start=1):
        slide_title = ""
        text_parts: list[str] = []
        for shape in slide.shapes:
            if shape.has_text_frame:
                lines = [
                    p.text.strip()
                    for p in shape.text_frame.paragraphs
                    if p.text and p.text.strip()
                ]
                if not lines:
                    continue
                if shape == getattr(slide.shapes, "title", None) and not slide_title:
                    slide_title = lines[0]
                    if slide_num == 1 and not first_slide_title:
                        first_slide_title = slide_title
                    if len(lines) > 1:
                        text_parts.extend(lines[1:])
                else:
                    text_parts.extend(lines)
            elif shape.has_table:
                tbl = shape.table
                rows = [
                    [_escape_md_cell(cell.text) for cell in row.cells]
                    for row in tbl.rows
                ]
                if rows:
                    text_parts.append(_rows_to_markdown_table(rows[0], rows[1:]))

        notes_text = ""
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame:
            notes_text = slide.notes_slide.notes_text_frame.text.strip()

        if not slide_title and not text_parts and not notes_text:
            continue

        heading = slide_title or f"第 {slide_num} 页幻灯片"
        sections: list[str] = [f"## 第 {slide_num} 页：{heading}"]
        if text_parts:
            sections.append("\n".join(text_parts))
        if notes_text:
            sections.append(f"\n> 演讲者备注：{notes_text}")
        body = "\n\n".join(sections)

        chunks.append(
            ParsedChunk(
                chunk_id=f"chk_{uuid.uuid4().hex[:14]}",
                chunk_index=len(chunks),
                clause_code=f"第 {slide_num} 页",
                section_path=f"{str(overrides.get('title') or first_slide_title or stem).strip()} > 第 {slide_num} 页 {heading}",
                heading=heading,
                content=body,
                parent_content=body,
                line_start=1,
                line_end=max(1, len(body.splitlines())),
                page_number=slide_num,
            )
        )

    if not chunks:
        raise EnterpriseParseError("该 PPTX 演示文稿未检测到可提取文字（疑似纯图片幻灯片）")

    meta = _build_metadata(
        filename=filename,
        overrides=overrides,
        fallback_policy_code=fallback_policy_code,
        location_unit="page",
        default_title=first_slide_title or stem,
        chunks=chunks,
    )
    return ParsedDocument(metadata=meta, chunks=chunks, raw_lines=[])


def parse_csv_document(
    raw_bytes: bytes,
    *,
    filename: str,
    overrides: dict[str, Any] | None = None,
    fallback_policy_code: str | None = None,
) -> ParsedDocument:
    """解析 CSV（自动兼容 UTF-8 / UTF-8-BOM / GB18030），按行批转为 Markdown 表格分块。"""
    overrides = overrides or {}
    decoded: str | None = None
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            decoded = raw_bytes.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if decoded is None:
        raise EnterpriseParseError("CSV 编码无法识别，请另存为 UTF-8 后重试")

    reader = csv.reader(io.StringIO(decoded))
    non_empty: list[tuple[int, list[str]]] = []
    for idx, row in enumerate(reader, start=1):
        cells = [_escape_md_cell(c) for c in row]
        if any(cells):
            non_empty.append((idx, cells))
    if not non_empty:
        raise EnterpriseParseError("CSV 文件内容为空")

    title = str(overrides.get("title") or Path(filename).stem).strip()
    headers = non_empty[0][1]
    data_rows = non_empty[1:] if len(non_empty) > 1 else []
    chunks: list[ParsedChunk] = []

    if not data_rows:
        body = " | ".join(headers)
        chunks.append(
            ParsedChunk(
                chunk_id=f"chk_{uuid.uuid4().hex[:14]}",
                chunk_index=0,
                clause_code="第 1 行",
                section_path=title,
                heading=title,
                content=body,
                parent_content=body,
                line_start=1,
                line_end=1,
            )
        )
    else:
        for offset in range(0, len(data_rows), 20):
            batch = data_rows[offset : offset + 20]
            start_r, end_r = batch[0][0], batch[-1][0]
            md = _rows_to_markdown_table(headers, [r for _, r in batch])
            chunks.append(
                ParsedChunk(
                    chunk_id=f"chk_{uuid.uuid4().hex[:14]}",
                    chunk_index=len(chunks),
                    clause_code=f"第 {start_r}-{end_r} 行",
                    section_path=f"{title} > 第 {start_r}-{end_r} 行",
                    heading=title,
                    content=md,
                    parent_content=md,
                    line_start=start_r,
                    line_end=end_r,
                )
            )

    meta = _build_metadata(
        filename=filename,
        overrides=overrides,
        fallback_policy_code=fallback_policy_code,
        location_unit="line",
        default_title=title,
        chunks=chunks,
    )
    return ParsedDocument(metadata=meta, chunks=chunks, raw_lines=decoded.splitlines())


class _SemanticHtmlExtractor(HTMLParser):
    _SKIP_TAGS = {"script", "style", "noscript", "svg"}
    _BLOCK_TAGS = {"p", "div", "li", "tr", "h1", "h2", "h3", "h4", "pre", "blockquote", "section", "article"}

    def __init__(self) -> None:
        super().__init__()
        self._skip_depth = 0
        self._in_title = False
        self.page_title = ""
        self.blocks: list[tuple[str, str]] = []  # (kind, text)
        self._cur_kind = "p"
        self._buf: list[str] = []

    def _flush(self) -> None:
        text = re.sub(r"\s+", " ", "".join(self._buf)).strip()
        self._buf = []
        if text:
            self.blocks.append((self._cur_kind, text))

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in self._SKIP_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth > 0:
            return
        if t == "title":
            self._in_title = True
        elif t in self._BLOCK_TAGS:
            self._flush()
            self._cur_kind = "h" if t in {"h1", "h2", "h3", "h4"} else "p"
        elif t in {"td", "th"}:
            self._buf.append(" | ")
        elif t == "br":
            self._buf.append("\n")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in self._SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
            return
        if self._skip_depth > 0:
            return
        if t == "title":
            self._in_title = False
        elif t in self._BLOCK_TAGS:
            self._flush()
            self._cur_kind = "p"

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0:
            return
        if self._in_title:
            self.page_title += data.strip()
        else:
            self._buf.append(data)


def parse_html_document(
    raw_bytes: bytes,
    *,
    filename: str,
    overrides: dict[str, Any] | None = None,
    fallback_policy_code: str | None = None,
) -> ParsedDocument:
    """解析 HTML / HTM 文档，剔除脚本样式并保留标题层级与段落。"""
    overrides = overrides or {}
    text = raw_bytes.decode("utf-8", errors="replace")
    parser = _SemanticHtmlExtractor()
    parser.feed(text)
    parser.close()
    parser._flush()

    if not parser.blocks:
        raise EnterpriseParseError("HTML 文档未提取到有效正文内容")

    title = str(overrides.get("title") or parser.page_title or Path(filename).stem).strip()
    chunks: list[ParsedChunk] = []
    cur_heading = title
    buf: list[str] = []
    p_start = 1
    p_idx = 0

    def flush_buf() -> None:
        nonlocal buf, p_start
        if not buf:
            return
        content = "\n\n".join(buf)
        chunks.append(
            ParsedChunk(
                chunk_id=f"chk_{uuid.uuid4().hex[:14]}",
                chunk_index=len(chunks),
                clause_code=f"第 {p_start}-{p_idx} 段" if p_idx > p_start else f"第 {p_start} 段",
                section_path=f"{title} > {cur_heading}" if cur_heading != title else title,
                heading=cur_heading,
                content=content,
                parent_content=content,
                line_start=p_start,
                line_end=max(p_start, p_idx),
                paragraph_start=p_start,
                paragraph_end=max(p_start, p_idx),
            )
        )
        buf = []
        p_start = p_idx + 1

    for kind, blk in parser.blocks:
        p_idx += 1
        if kind == "h":
            flush_buf()
            cur_heading = blk[:120]
            p_start = p_idx
            continue
        if buf and sum(len(x) for x in buf) + len(blk) > 650:
            flush_buf()
        buf.append(blk)
    flush_buf()

    meta = _build_metadata(
        filename=filename,
        overrides=overrides,
        fallback_policy_code=fallback_policy_code,
        location_unit="paragraph",
        default_title=title,
        chunks=chunks,
    )
    return ParsedDocument(metadata=meta, chunks=chunks, raw_lines=[])


def ocr_extract_pages(raw_bytes: bytes, *, filename: str) -> list[tuple[int, str]] | None:
    """可选外部 OCR / 版面服务适配（MinerU / PaddleOCR / Docling HTTP 接口）。

    环境变量：
    - `WIKIVELA_OCR_ENDPOINT`: 如 `http://127.0.0.1:8888/ocr`
    - `WIKIVELA_OCR_TOKEN`: 可选 Bearer 凭据
    返回 `[(page_number, text), ...]`；未配置时返回 `None`。
    """
    endpoint = os.environ.get("WIKIVELA_OCR_ENDPOINT", "").strip()
    if not endpoint:
        return None
    headers: dict[str, str] = {}
    token = os.environ.get("WIKIVELA_OCR_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    timeout = float(os.environ.get("WIKIVELA_OCR_TIMEOUT", "60"))
    with httpx.Client(timeout=timeout) as client:
        resp = client.post(
            endpoint,
            headers=headers,
            files={"file": (filename, raw_bytes, "application/octet-stream")},
        )
        resp.raise_for_status()
        data = resp.json()

    pages: list[tuple[int, str]] = []
    if isinstance(data, dict) and isinstance(data.get("pages"), list):
        for idx, item in enumerate(data["pages"], start=1):
            if isinstance(item, dict):
                pg = int(item.get("page") or idx)
                txt = str(item.get("text") or "").strip()
            else:
                pg, txt = idx, str(item).strip()
            if txt:
                pages.append((pg, txt))
    elif isinstance(data, dict) and isinstance(data.get("text"), str) and data["text"].strip():
        pages.append((1, data["text"].strip()))
    return pages
