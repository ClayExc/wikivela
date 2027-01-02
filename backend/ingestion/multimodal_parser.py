"""v0.8 C1：图片与文档内嵌图按需解析（OCR 协议预设：WikiVela / MinerU / PaddleOCR / Docling + 可选 VLM 视觉描述）。

严格溯源与诚实边界：
1. 明确区分「原文文本」「OCR 识别文本（ocr_text）」「视觉模型描述（vlm_caption）」，保留页码与图片编号；
2. 未配置 OCR 且未配置 VLM 时，绝不产出空白成功索引，返回明确可操作的错误提示；
3. 支持独立图片（.png/.jpg/.jpeg/.webp）以及 PDF/DOCX/PPTX 中的内嵌图提取。
"""

from __future__ import annotations

import base64
import io
import os
import uuid
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from backend.ingestion.markdown_parser import (
    MarkdownParseError,
    ParsedChunk,
    ParsedDocument,
    ParsedMetadata,
    build_summary,
    parse_iso_date,
)

IMAGE_EXTENSIONS = {"png", "jpg", "jpeg", "webp"}


@dataclass
class ExtractedImage:
    image_id: str
    filename: str
    mime_type: str
    data: bytes
    page_number: int | None = None


def _guess_mime(ext: str) -> str:
    e = ext.lower().lstrip(".")
    return {
        "png": "image/png",
        "jpg": "image/jpeg",
        "jpeg": "image/jpeg",
        "webp": "image/webp",
    }.get(e, "image/png")


def extract_embedded_images(raw_bytes: bytes, file_format: str) -> list[ExtractedImage]:
    """从 DOCX / PPTX / PDF 中提取内嵌图片（受体积与数量上限保护）。"""
    fmt = file_format.lower().lstrip(".")
    images: list[ExtractedImage] = []
    max_images = 20

    if fmt in {"docx", "pptx"}:
        prefix = "word/media/" if fmt == "docx" else "ppt/media/"
        try:
            with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
                for idx, name in enumerate(sorted(zf.namelist()), start=1):
                    if not name.startswith(prefix):
                        continue
                    ext = Path(name).suffix.lower().lstrip(".")
                    if ext not in IMAGE_EXTENSIONS:
                        continue
                    blob = zf.read(name)
                    if not blob or len(blob) > 5 * 1024 * 1024:
                        continue
                    images.append(
                        ExtractedImage(
                            image_id=f"img_{idx:02d}",
                            filename=Path(name).name,
                            mime_type=_guess_mime(ext),
                            data=blob,
                            page_number=None,
                        )
                    )
                    if len(images) >= max_images:
                        break
        except Exception:
            return []
        return images

    if fmt == "pdf":
        try:
            from pypdf import PdfReader

            reader = PdfReader(io.BytesIO(raw_bytes))
            counter = 0
            for page_idx, page in enumerate(reader.pages, start=1):
                for img in getattr(page, "images", []) or []:
                    blob = getattr(img, "data", b"")
                    if not blob or len(blob) > 5 * 1024 * 1024:
                        continue
                    counter += 1
                    fname = getattr(img, "name", f"page{page_idx}_img{counter}.png")
                    ext = Path(fname).suffix.lower().lstrip(".") or "png"
                    images.append(
                        ExtractedImage(
                            image_id=f"p{page_idx}_img{counter:02d}",
                            filename=fname,
                            mime_type=_guess_mime(ext),
                            data=blob,
                            page_number=page_idx,
                        )
                    )
                    if len(images) >= max_images:
                        return images
        except Exception:
            return []
    return images


def _parse_ocr_response(data: Any, ocr_format: str = "auto") -> str:
    """兼容 WikiVela / MinerU / PaddleOCR / Docling 四类开源 OCR 响应格式。"""
    if isinstance(data, str):
        return data.strip()
    if not isinstance(data, dict):
        return ""

    # 1) WikiVela 标准格式: {"text": "..."} 或 {"pages": [{"text": "..."}]}
    if ocr_format in {"auto", "wikivela"}:
        if isinstance(data.get("text"), str) and data["text"].strip():
            return data["text"].strip()
        if isinstance(data.get("pages"), list):
            parts = [str(p.get("text") or "").strip() for p in data["pages"] if isinstance(p, dict)]
            joined = "\n".join(p for p in parts if p)
            if joined:
                return joined

    # 2) MinerU 格式: {"md_content": "..."} 或 {"results": {"...": {"md_content": "..."}}}
    if ocr_format in {"auto", "mineru"}:
        if isinstance(data.get("md_content"), str) and data["md_content"].strip():
            return data["md_content"].strip()
        res = data.get("results")
        if isinstance(res, dict):
            parts = [
                str(v.get("md_content") or "").strip()
                for v in res.values()
                if isinstance(v, dict)
            ]
            joined = "\n".join(p for p in parts if p)
            if joined:
                return joined

    # 3) PaddleOCR 格式: {"result": {"ocrResults": [{"prunedResult": {"rec_texts": [...]}}]}} 或 {"lines": [...]}
    if ocr_format in {"auto", "paddleocr"}:
        if isinstance(data.get("lines"), list):
            lines = [str(x.get("text") if isinstance(x, dict) else x).strip() for x in data["lines"]]
            joined = "\n".join(l for l in lines if l)
            if joined:
                return joined
        res = data.get("result")
        if isinstance(res, dict) and isinstance(res.get("ocrResults"), list):
            texts: list[str] = []
            for item in res["ocrResults"]:
                pruned = item.get("prunedResult") if isinstance(item, dict) else None
                if isinstance(pruned, dict) and isinstance(pruned.get("rec_texts"), list):
                    texts.extend(str(t).strip() for t in pruned["rec_texts"] if str(t).strip())
            if texts:
                return "\n".join(texts)

    # 4) Docling 格式: {"document": {"md_content": "..."}} 或 {"markdown": "..."}
    if ocr_format in {"auto", "docling"}:
        if isinstance(data.get("markdown"), str) and data["markdown"].strip():
            return data["markdown"].strip()
        doc = data.get("document")
        if isinstance(doc, dict) and isinstance(doc.get("md_content"), str):
            return doc["md_content"].strip()

    return ""


_LOCAL_OCR_INSTANCE: Any = None


def is_local_ocr_enabled() -> bool:
    return (
        os.environ.get("WIKIVELA_LOCAL_OCR_ENABLED", "").strip().lower() in {"1", "true", "yes", "on"}
        or os.environ.get("WIKIVELA_OCR_FORMAT", "").strip().lower() == "rapidocr"
    )


def _call_local_rapidocr(image: ExtractedImage) -> str | None:
    """运行本机 RapidOCR ONNX 实例识别图片文字（无需外部 HTTP 服务）。"""
    global _LOCAL_OCR_INSTANCE
    try:
        if _LOCAL_OCR_INSTANCE is None:
            from rapidocr_onnxruntime import RapidOCR

            _LOCAL_OCR_INSTANCE = RapidOCR()
        result, _ = _LOCAL_OCR_INSTANCE(image.data)
        if not result:
            return None
        lines = [str(item[1]).strip() for item in result if len(item) >= 2 and str(item[1]).strip()]
        return "\n".join(lines) if lines else None
    except Exception:
        return None


def call_ocr_for_image(image: ExtractedImage) -> str | None:
    """调用外部 OCR 服务或显式启用的本机 RapidOCR 实例识别单张图片文字。"""
    endpoint = os.environ.get("WIKIVELA_OCR_ENDPOINT", "").strip()
    if endpoint:
        ocr_format = os.environ.get("WIKIVELA_OCR_FORMAT", "auto").strip().lower() or "auto"
        api_key = os.environ.get("WIKIVELA_OCR_API_KEY", "").strip()
        headers: dict[str, str] = {}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        try:
            with httpx.Client(timeout=30.0) as client:
                resp = client.post(
                    endpoint,
                    headers=headers,
                    files={"file": (image.filename, image.data, image.mime_type)},
                )
                resp.raise_for_status()
                parsed = _parse_ocr_response(resp.json(), ocr_format=ocr_format)
                return parsed or None
        except Exception:
            return None
    if is_local_ocr_enabled():
        return _call_local_rapidocr(image)
    return None


def call_vlm_for_image(image: ExtractedImage) -> str | None:
    """调用可选多模态视觉模型（OpenAI Vision 兼容协议）生成图片文字说明。"""
    base_url = os.environ.get("WIKIVELA_VLM_BASE_URL", "").strip().rstrip("/")
    model = os.environ.get("WIKIVELA_VLM_MODEL", "").strip()
    if not base_url or not model:
        return None
    api_key = os.environ.get("WIKIVELA_VLM_API_KEY", "").strip()
    headers: dict[str, str] = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    b64 = base64.b64encode(image.data).decode("ascii")
    data_url = f"data:{image.mime_type};base64,{b64}"
    endpoint = base_url if base_url.endswith("/chat/completions") else f"{base_url}/chat/completions"
    payload = {
        "model": model,
        "messages": [
            {
                "role": "user",
                "content": [
                    {
                        "type": "text",
                        "text": "请客观提取图片中的全部文字、表格数值与关键架构关系，用简洁中文分段输出，不要编造未出现的信息。",
                    },
                    {"type": "image_url", "image_url": {"url": data_url}},
                ],
            }
        ],
        "temperature": 0.1,
    }
    try:
        with httpx.Client(timeout=25.0) as client:
            resp = client.post(endpoint, headers=headers, json=payload)
            resp.raise_for_status()
            body = resp.json()
        choices = body.get("choices") or []
        if choices and isinstance(choices[0], dict):
            msg = choices[0].get("message") or {}
            content = str(msg.get("content") or "").strip()
            return content or None
    except Exception:
        return None
    return None


def parse_image_document(
    raw_bytes: bytes,
    *,
    filename: str,
    overrides: dict[str, Any] | None = None,
    fallback_policy_code: str | None = None,
) -> ParsedDocument:
    """解析独立图片文件（.png/.jpg/.jpeg/.webp），区分 OCR 识别文本与 VLM 视觉描述。"""
    overrides = overrides or {}
    if not raw_bytes:
        raise MarkdownParseError("上传的图片文件为空")
    ext = Path(filename).suffix.lower().lstrip(".") or "png"
    img = ExtractedImage(
        image_id="img_01",
        filename=filename,
        mime_type=_guess_mime(ext),
        data=raw_bytes,
        page_number=1,
    )
    ocr_text = call_ocr_for_image(img)
    vlm_text = call_vlm_for_image(img)

    if not ocr_text and not vlm_text:
        raise MarkdownParseError(
            "未配置可用的图片 OCR 服务（WIKIVELA_OCR_ENDPOINT）或视觉模型（WIKIVELA_VLM_BASE_URL / _MODEL），"
            "无法解析图片内容（已拒绝写入空索引）。"
        )

    chunks: list[ParsedChunk] = []
    idx = 0
    if ocr_text:
        chunks.append(
            ParsedChunk(
                chunk_id=f"chk_{uuid.uuid4().hex[:12]}",
                chunk_index=idx,
                clause_code=f"{img.image_id}·OCR",
                section_path=f"图片 {img.filename} > OCR 识别文本 ({img.image_id})",
                heading=f"图片 OCR 识别：{img.filename}",
                content=f"[来源类型: ocr_text | 图片: {img.image_id}]\n{ocr_text}",
                parent_content=f"[来源类型: ocr_text | 图片: {img.image_id}]\n{ocr_text}",
                line_start=1,
                line_end=max(1, ocr_text.count("\n") + 1),
                page_number=1,
                paragraph_start=1,
                paragraph_end=1,
            )
        )
        idx += 1
    if vlm_text:
        chunks.append(
            ParsedChunk(
                chunk_id=f"chk_{uuid.uuid4().hex[:12]}",
                chunk_index=idx,
                clause_code=f"{img.image_id}·VLM",
                section_path=f"图片 {img.filename} > 视觉模型描述 ({img.image_id})",
                heading=f"图片视觉描述：{img.filename}",
                content=f"[来源类型: vlm_caption | 图片: {img.image_id}]\n{vlm_text}",
                parent_content=f"[来源类型: vlm_caption | 图片: {img.image_id}]\n{vlm_text}",
                line_start=1,
                line_end=max(1, vlm_text.count("\n") + 1),
                page_number=1,
                paragraph_start=idx + 1,
                paragraph_end=idx + 1,
            )
        )

    effective_from = parse_iso_date(overrides.get("effective_from"), field_name="effective_from")
    effective_to = parse_iso_date(overrides.get("effective_to"), field_name="effective_to")
    stem = Path(filename).stem
    title = str(overrides.get("title") or stem).strip()
    explicit_code = str(overrides.get("policy_code") or "").strip()
    policy_code = explicit_code or fallback_policy_code or f"IMG-{uuid.uuid4().hex[:8].upper()}"

    meta = ParsedMetadata(
        policy_code=policy_code,
        title=title,
        version_label=str(overrides.get("version_label") or "v1.0").strip(),
        effective_from=effective_from,
        effective_to=effective_to,
        date_basis=str(overrides.get("date_basis") or "申请日").strip(),
        category=str(overrides.get("category") or "图片资料").strip(),
        has_explicit_policy_code=bool(explicit_code),
        location_unit="page",
        summary=build_summary(chunks),
    )
    return ParsedDocument(metadata=meta, chunks=chunks)


def enrich_document_with_embedded_images(
    doc: ParsedDocument, *, raw_bytes: bytes, file_format: str
) -> ParsedDocument:
    """当已配置外部 OCR、本地 RapidOCR 或 VLM 时，为 PDF/DOCX/PPTX 追加内嵌图解析分块（保留页码与图片编号）。"""
    has_ocr = bool(os.environ.get("WIKIVELA_OCR_ENDPOINT", "").strip()) or is_local_ocr_enabled()
    has_vlm = bool(
        os.environ.get("WIKIVELA_VLM_BASE_URL", "").strip()
        and os.environ.get("WIKIVELA_VLM_MODEL", "").strip()
    )
    if not has_ocr and not has_vlm:
        return doc
    imgs = extract_embedded_images(raw_bytes, file_format)
    if not imgs:
        return doc

    extra_chunks: list[ParsedChunk] = []
    next_idx = len(doc.chunks)
    for img in imgs:
        ocr_text = call_ocr_for_image(img) if has_ocr else None
        vlm_text = call_vlm_for_image(img) if has_vlm else None
        page_label = f"第 {img.page_number} 页" if img.page_number else "内嵌图"
        if ocr_text:
            extra_chunks.append(
                ParsedChunk(
                    chunk_id=f"chk_{uuid.uuid4().hex[:12]}",
                    chunk_index=next_idx,
                    clause_code=f"{img.image_id}·OCR",
                    section_path=f"{page_label} > 内嵌图 {img.image_id} (OCR)",
                    heading=f"{page_label}内嵌图 OCR ({img.filename})",
                    content=f"[来源类型: ocr_text | 位置: {page_label} | 图片: {img.image_id}]\n{ocr_text}",
                    parent_content=f"[来源类型: ocr_text | 位置: {page_label} | 图片: {img.image_id}]\n{ocr_text}",
                    line_start=1,
                    line_end=max(1, ocr_text.count("\n") + 1),
                    page_number=img.page_number,
                    paragraph_start=next_idx + 1,
                    paragraph_end=next_idx + 1,
                )
            )
            next_idx += 1
        if vlm_text:
            extra_chunks.append(
                ParsedChunk(
                    chunk_id=f"chk_{uuid.uuid4().hex[:12]}",
                    chunk_index=next_idx,
                    clause_code=f"{img.image_id}·VLM",
                    section_path=f"{page_label} > 内嵌图 {img.image_id} (VLM)",
                    heading=f"{page_label}内嵌图描述 ({img.filename})",
                    content=f"[来源类型: vlm_caption | 位置: {page_label} | 图片: {img.image_id}]\n{vlm_text}",
                    parent_content=f"[来源类型: vlm_caption | 位置: {page_label} | 图片: {img.image_id}]\n{vlm_text}",
                    line_start=1,
                    line_end=max(1, vlm_text.count("\n") + 1),
                    page_number=img.page_number,
                    paragraph_start=next_idx + 1,
                    paragraph_end=next_idx + 1,
                )
            )
            next_idx += 1
    if extra_chunks:
        doc.chunks.extend(extra_chunks)
    return doc
