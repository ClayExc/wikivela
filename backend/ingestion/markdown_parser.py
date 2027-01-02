"""结构化 Markdown 解析与可定位条款分块器。

保留 v0.1 全部 Frontmatter 元数据与条款行号能力，并在 v0.2 中解除对普通 Markdown
“必须写 YAML / 必须带制度文号”的隐性依赖：未显式声明 policy_code 时不再用文件名作
唯一标识，改由稳定文档身份管理，避免同名不同内容冲突。
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any

import yaml


class MarkdownParseError(ValueError):
    """文档结构、编码或元数据解析失败时抛出，由文档服务记录到失败任务中。"""


@dataclass(frozen=True)
class ParsedMetadata:
    policy_code: str
    title: str
    version_label: str
    effective_from: str | None
    effective_to: str | None
    date_basis: str
    category: str
    has_explicit_policy_code: bool = False
    location_unit: str = "line"
    summary: str = ""


@dataclass(frozen=True)
class ParsedChunk:
    chunk_id: str
    chunk_index: int
    clause_code: str
    section_path: str
    heading: str
    content: str
    parent_content: str
    line_start: int
    line_end: int
    page_number: int | None = None
    paragraph_start: int | None = None
    paragraph_end: int | None = None


@dataclass(frozen=True)
class ParsedDocument:
    metadata: ParsedMetadata
    chunks: list[ParsedChunk]
    raw_lines: list[str] = field(default_factory=list)


_HEADING_RE = re.compile(r"^(#{1,4})\s+(.+?)\s*$")
_CLAUSE_CODE_RE = re.compile(
    r"^(第[一二三四五六七八九十百零\d]+[条款节章]|[A-Za-z]?\d+(?:\.\d+)+)"
)


def parse_iso_date(value: Any, *, field_name: str) -> str | None:
    """严格校验 YYYY-MM-DD 真实日历日期，防止静默接受非法日期。"""

    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    text = str(value).strip()
    if not text or text.lower() in {"null", "none", "~"}:
        return None
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        raise MarkdownParseError(
            f"字段 {field_name} 日期格式无效: '{text}'，要求 YYYY-MM-DD"
        )
    try:
        parsed = date.fromisoformat(text)
    except ValueError as exc:
        raise MarkdownParseError(
            f"字段 {field_name} 不是合法日历日期: '{text}'"
        ) from exc
    return parsed.isoformat()


def _extract_frontmatter(raw_text: str) -> tuple[dict[str, Any], list[str], int]:
    """解析顶部 YAML Frontmatter，返回元数据、正文行及正文起始 1-based 行号。"""

    normalized = raw_text.replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")
    if not lines or lines[0].strip() != "---":
        return {}, lines, 1

    closing_idx: int | None = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            closing_idx = idx
            break
    if closing_idx is None:
        raise MarkdownParseError("YAML Frontmatter 未闭合（缺少结束分隔符 ---）")

    yaml_text = "\n".join(lines[1:closing_idx])
    try:
        loaded = yaml.load(yaml_text, Loader=yaml.BaseLoader)
    except yaml.YAMLError as exc:
        raise MarkdownParseError(f"YAML Frontmatter 语法错误: {exc}") from exc

    if loaded is None:
        loaded = {}
    if not isinstance(loaded, dict):
        raise MarkdownParseError("YAML Frontmatter 顶层必须为键值对映射")

    body_lines = lines[closing_idx + 1 :]
    body_start_line = closing_idx + 2
    return loaded, body_lines, body_start_line


def _extract_clause_code(heading: str, fallback_index: int) -> str:
    match = _CLAUSE_CODE_RE.match(heading.strip())
    if match:
        return match.group(1)
    return f"§{fallback_index}"


def _split_section_text(
    text: str,
    *,
    max_chars: int = 650,
) -> list[str]:
    """切分超长章节并保持 Markdown 表格表头与完整行不截断。"""

    stripped = text.strip()
    if len(stripped) <= max_chars:
        return [stripped]

    paragraphs = re.split(r"\n{2,}", stripped)
    chunks: list[str] = []
    buffer = ""

    def flush() -> None:
        nonlocal buffer
        if buffer.strip():
            chunks.append(buffer.strip())
            buffer = ""

    for para_idx, para in enumerate(paragraphs):
        para_lines = [ln for ln in para.splitlines() if ln.strip()]
        is_table = (
            len(para_lines) >= 3
            and para_lines[0].lstrip().startswith("|")
            and re.match(r"^\s*\|[\s:\-|]+\|\s*$", para_lines[1]) is not None
        )
        if is_table:
            from backend.research.table_parser import (
                extract_table_metadata,
                format_table_meta_annotation,
            )

            prev_para = paragraphs[para_idx - 1] if para_idx > 0 else ""
            next_para = paragraphs[para_idx + 1] if para_idx + 1 < len(paragraphs) else ""
            surrounding = f"{prev_para}\n{next_para}".strip()
            t_meta = extract_table_metadata(para, surrounding_text=surrounding)
            t_annot = format_table_meta_annotation(t_meta)

            if len(para) > max_chars:
                flush()
                header = para_lines[:2]
                current = list(header)
                for row in para_lines[2:]:
                    candidate = "\n".join([*current, row])
                    if len(candidate) > max_chars and len(current) > len(header):
                        part = "\n".join(current)
                        chunks.append(f"{part}\n{t_annot}" if t_annot else part)
                        current = [*header, row]
                    else:
                        current.append(row)
                if len(current) > len(header):
                    part = "\n".join(current)
                    chunks.append(f"{part}\n{t_annot}" if t_annot else part)
                continue
            elif t_annot and "【表格口径】" not in para:
                para = f"{para}\n{t_annot}"

        candidate = f"{buffer}\n\n{para}" if buffer else para
        if len(candidate) > max_chars and buffer:
            flush()
            buffer = para
        else:
            buffer = candidate

    flush()
    return chunks or [stripped]


def build_summary(chunks: list[ParsedChunk], max_len: int = 160) -> str:
    """从首个有效文本分块生成资料列表摘要，便于日常浏览。"""

    for chunk in chunks:
        lines = [
            ln.strip()
            for ln in chunk.content.splitlines()
            if ln.strip() and not ln.lstrip().startswith("#")
        ]
        if lines:
            text = " ".join(lines)
            return text[:max_len].rstrip() + ("..." if len(text) > max_len else "")
    return ""


def parse_markdown_document(
    raw_bytes: bytes,
    *,
    filename: str,
    overrides: dict[str, Any] | None = None,
    fallback_policy_code: str | None = None,
) -> ParsedDocument:
    """将 Markdown 字节流解析为元数据与可定位条款分块列表。"""

    overrides = overrides or {}
    if not raw_bytes or not raw_bytes.strip():
        raise MarkdownParseError("文档内容为空，无法解析")
    try:
        raw_text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise MarkdownParseError("文档编码不是合法 UTF-8 文本") from exc

    fm, body_lines, body_start_line = _extract_frontmatter(raw_text)
    full_lines = raw_text.replace("\r\n", "\n").replace("\r", "\n").split("\n")

    def pick(key: str, default: Any = None) -> Any:
        override_val = overrides.get(key)
        if override_val is not None and str(override_val).strip() != "":
            return override_val
        return fm.get(key, default)

    effective_from = parse_iso_date(
        pick("effective_from"), field_name="effective_from"
    )
    effective_to = parse_iso_date(
        pick("effective_to"), field_name="effective_to"
    )
    if effective_from and effective_to and effective_to < effective_from:
        raise MarkdownParseError(
            f"生效区间无效：失效日期 {effective_to} 早于生效日期 {effective_from}"
        )

    first_h1: str | None = None
    for ln in body_lines:
        m = _HEADING_RE.match(ln)
        if m and len(m.group(1)) == 1:
            first_h1 = m.group(2).strip()
            break

    stem = Path(filename).stem
    title = str(pick("title") or first_h1 or stem).strip()

    explicit_code = str(pick("policy_code") or "").strip()
    has_explicit_policy_code = bool(explicit_code)
    policy_code = explicit_code or fallback_policy_code or f"DOC-{uuid.uuid4().hex[:8].upper()}"

    version_label = str(pick("version_label") or "v1.0").strip()
    date_basis = str(pick("date_basis") or "申请日").strip()
    category = str(pick("category") or "通用资料").strip()

    if not version_label:
        raise MarkdownParseError("缺少版本标识 version_label")

    sections: list[dict[str, Any]] = []
    heading_stack: list[tuple[int, str]] = []
    current_heading = title
    current_path = title
    current_lines: list[tuple[int, str]] = []

    def commit_section() -> None:
        nonlocal current_lines
        non_empty = [
            (ln_no, txt) for ln_no, txt in current_lines if txt.strip()
        ]
        if not non_empty:
            current_lines = []
            return
        if len(non_empty) == 1 and _HEADING_RE.match(non_empty[0][1]):
            current_lines = []
            return
        content = "\n".join(txt for _, txt in current_lines).strip()
        sections.append(
            {
                "heading": current_heading,
                "section_path": current_path,
                "content": content,
                "line_start": non_empty[0][0],
                "line_end": non_empty[-1][0],
            }
        )
        current_lines = []

    for offset, line in enumerate(body_lines):
        line_no = body_start_line + offset
        match = _HEADING_RE.match(line)
        if match:
            commit_section()
            level = len(match.group(1))
            heading_text = match.group(2).strip()
            while heading_stack and heading_stack[-1][0] >= level:
                heading_stack.pop()
            heading_stack.append((level, heading_text))
            current_heading = heading_text
            path_parts = [h for lvl, h in heading_stack if lvl >= 2]
            current_path = " > ".join(path_parts) if path_parts else heading_text
            current_lines = [(line_no, line)]
        else:
            current_lines.append((line_no, line))
    commit_section()

    if not sections:
        raise MarkdownParseError("文档正文未解析出有效段落内容")

    chunks: list[ParsedChunk] = []
    chunk_index = 0
    for sec_idx, sec in enumerate(sections, start=1):
        clause_code = _extract_clause_code(sec["heading"], sec_idx)
        parent_content = sec["content"]
        sub_parts = _split_section_text(parent_content)
        for part in sub_parts:
            chunks.append(
                ParsedChunk(
                    chunk_id=f"chk_{uuid.uuid4().hex[:14]}",
                    chunk_index=chunk_index,
                    clause_code=clause_code,
                    section_path=sec["section_path"],
                    heading=sec["heading"],
                    content=part,
                    parent_content=parent_content,
                    line_start=sec["line_start"],
                    line_end=sec["line_end"],
                )
            )
            chunk_index += 1

    metadata = ParsedMetadata(
        policy_code=policy_code,
        title=title,
        version_label=version_label,
        effective_from=effective_from,
        effective_to=effective_to,
        date_basis=date_basis,
        category=category,
        has_explicit_policy_code=has_explicit_policy_code,
        location_unit="line",
        summary=build_summary(chunks),
    )

    return ParsedDocument(
        metadata=metadata,
        chunks=chunks,
        raw_lines=full_lines,
    )
