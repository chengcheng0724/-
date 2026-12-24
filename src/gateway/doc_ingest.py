"""Document parsing, scanned-PDF guard, preview chunking, AI classification, and Dify KB import."""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timezone
import difflib
from io import BytesIO
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
from typing import Any
from urllib.parse import quote

import httpx

from .config import GatewaySettings

MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB
MAX_TEXT_CHARS = 500_000
ALLOWED_EXTENSIONS = frozenset({".md", ".txt", ".docx", ".pdf", ".xlsx", ".pptx"})
ALLOWED_TIERS = frozenset({"general_policy", "aftersales_tech"})
ALLOWED_CHUNK_MODES = frozenset({"auto", "heading"})
ALLOWED_DEDUP_MODES = frozenset({"keep_all", "drop_duplicates", "drop_similar", "custom_drop"})
CORE_PROTECTED_V1_DOCS = frozenset(
    {
        "01_武汉华兴隆管理制度汇编_V1清洗版.md",
        "02_跨章联动规则矩阵.md",
        "03_未入库外部制度边界声明.md",
    }
)
NON_DELETABLE_V1_DOCS = CORE_PROTECTED_V1_DOCS | frozenset({"04_F08校对与撞号映射报告.md"})


def is_protected_doc(tier: str, doc_name: str) -> bool:
    """Core V1 handbook and system metadata files cannot be deleted via one-click delete."""
    clean = (doc_name or "").strip()
    return tier == "general_policy" and (clean in NON_DELETABLE_V1_DOCS or clean.startswith("04_F08"))
_EFFECTIVE_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_NUM_TOKEN_RE = re.compile(
    r"\d+(?:\.\d+)?\s*(?:万元|元|块|工作日|天|日|小时|分钟|次|%|％|个月|月|年|倍|公里|km|㎡|℃|kW|kw|MPa|bar|人|份)"
)
_REF_STRIP_RE = re.compile(
    r"\[(?:页码：)?p\.\s*\d+(?:[-–]\d+)?\]|\*\*\d+(?:\.\d+){1,4}(?:-[A-Za-z0-9.]+)?\*\*|\b\d+(?:\.\d+){2,4}(?:-[A-Za-z0-9.]+)?\b",
    re.IGNORECASE,
)
_SHINGLE_SIZE = 5
_PARA_DUP_THRESHOLD = 0.85
_PARA_MATCH_THRESHOLD = 0.45
_SEMANTIC_DUP_THRESHOLD = 0.82
_MAX_SEMANTIC_SCAN_BLOCKS = 40

DOC_TYPES: tuple[dict[str, str], ...] = (
    {
        "id": "admin_policy",
        "label": "行政考勤制度",
        "default_tier": "general_policy",
        "desc": "考勤打卡、请假休假、加班、奖惩、办公行为等公司行政制度",
    },
    {
        "id": "admin_notice",
        "label": "行政通知公告",
        "default_tier": "general_policy",
        "desc": "节假日调休、临时通知、规章补充说明等全员公告",
    },
    {
        "id": "equipment_manual",
        "label": "设备维护手册",
        "default_tier": "aftersales_tech",
        "desc": "暖通、热泵、光伏、智慧能源设备参数与维保说明书",
    },
    {
        "id": "fault_case",
        "label": "故障排查案例",
        "default_tier": "aftersales_tech",
        "desc": "现场报警码、常见故障诊断步骤与历史维保案例",
    },
    {
        "id": "operation_sop",
        "label": "岗位操作SOP",
        "default_tier": "aftersales_tech",
        "desc": "工程施工规范、现场调试流程、安全作业指导书",
    },
    {
        "id": "other_doc",
        "label": "其他资料",
        "default_tier": "general_policy",
        "desc": "其他待归档或跨部门通用参考资料",
    },
)

DOC_TYPE_BY_ID: dict[str, dict[str, str]] = {item["id"]: item for item in DOC_TYPES}
TIER_LABELS: dict[str, str] = {
    "general_policy": "全员行政制度知识库（V1）",
    "aftersales_tech": "售后维保与工程运维库（V2）",
}

_HEADING_RE = re.compile(
    r"^(?:#{1,3}\s+.+|第[一二三四五六七八九十百0-9]+[章节条篇]\s*.+|[一二三四五六七八九十]+、.+|\d+(?:\.\d+){0,2}\s+\S.+)$"
)
_FILENAME_BAD_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


class DocumentIngestError(ValueError):
    """User-facing validation or parsing error during document ingestion."""


class ScannedPdfError(DocumentIngestError):
    """Raised when an uploaded PDF appears to be an image-only scan without a text layer."""


def sanitize_filename(raw_name: str) -> tuple[str, str, str]:
    """Return (clean_original_name, extension_lower, stored_md_name)."""
    base = Path(str(raw_name or "").replace("\\", "/")).name.strip()
    base = _FILENAME_BAD_RE.sub("_", base).strip(". ")
    if not base:
        raise DocumentIngestError("请提供有效的文件名。")
    ext = Path(base).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise DocumentIngestError(
            f"暂不支持 {ext or '未知'} 格式，仅支持 .docx、.xlsx、.pptx、.md、.txt 和文字版 .pdf。"
        )
    stem = Path(base).stem.strip(". _")[:80] or "未命名文档"
    return f"{stem}{ext}", ext, f"{stem}.md"


def _decode_text_bytes(raw: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    raise DocumentIngestError("文本编码无法识别，请将文件另存为 UTF-8 编码后重新上传。")


def _extract_docx(raw: bytes) -> tuple[str, int]:
    from docx import Document
    from docx.oxml.table import CT_Tbl
    from docx.oxml.text.paragraph import CT_P
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    try:
        doc = Document(BytesIO(raw))
    except Exception as exc:
        raise DocumentIngestError("Word 文档损坏或不是有效的 .docx 文件（暂不支持旧版 .doc）。") from exc

    blocks: list[str] = []
    body = doc.element.body
    for child in body.iterchildren():
        if isinstance(child, CT_P):
            para = Paragraph(child, doc)
            text = para.text.strip()
            if not text:
                continue
            style_name = (para.style.name or "").lower() if para.style else ""
            if "heading 1" in style_name or style_name.startswith("标题 1"):
                blocks.append(f"# {text}")
            elif "heading 2" in style_name or style_name.startswith("标题 2"):
                blocks.append(f"## {text}")
            elif "heading 3" in style_name or style_name.startswith("标题 3"):
                blocks.append(f"### {text}")
            else:
                blocks.append(text)
        elif isinstance(child, CT_Tbl):
            tbl = Table(child, doc)
            rows_md: list[str] = []
            for r_idx, row in enumerate(tbl.rows):
                cells = [re.sub(r"\s+", " ", c.text.strip()).replace("|", "｜") for c in row.cells]
                if not any(cells):
                    continue
                rows_md.append("| " + " | ".join(cells) + " |")
                if r_idx == 0:
                    rows_md.append("| " + " | ".join(["---"] * len(cells)) + " |")
            if rows_md:
                blocks.append("\n".join(rows_md))
    return "\n\n".join(blocks), 0


def _extract_pdf(raw: bytes) -> tuple[str, int]:
    pages_text: list[str] = []
    page_count = 0
    try:
        from pypdf import PdfReader

        reader = PdfReader(BytesIO(raw))
        page_count = len(reader.pages)
        for idx, page in enumerate(reader.pages, start=1):
            txt = (page.extract_text() or "").strip()
            pages_text.append(txt)
    except ImportError:
        import pymupdf

        with pymupdf.open(stream=raw, filetype="pdf") as doc:
            page_count = len(doc)
            for page in doc:
                pages_text.append((page.get_text("text") or "").strip())
    except Exception as exc:
        raise DocumentIngestError("PDF 文件无法解析，可能已加密或损坏。") from exc

    if page_count == 0:
        raise DocumentIngestError("PDF 文件不包含任何页面。")

    non_ws_total = sum(len(re.sub(r"\s+", "", p)) for p in pages_text)
    avg_per_page = non_ws_total / max(1, page_count)
    if non_ws_total < 40 or (page_count >= 2 and avg_per_page < 15 and non_ws_total < 120):
        raise ScannedPdfError(
            "检测到该 PDF 为纯图片扫描件（可提取文字极少），无法直接切分入库。"
            "请先转为文字版 PDF、Word（.docx）或 Markdown（.md）后再上传。"
        )

    formatted: list[str] = []
    for idx, txt in enumerate(pages_text, start=1):
        if txt:
            formatted.append(f"## 第 {idx} 页\n\n{txt}")
    return "\n\n".join(formatted), page_count


def _format_xlsx_cell(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, bool):
        return "TRUE" if val else "FALSE"
    if isinstance(val, datetime):
        if val.hour or val.minute or val.second:
            return val.strftime("%Y-%m-%d %H:%M")
        return val.strftime("%Y-%m-%d")
    if isinstance(val, date):
        return val.strftime("%Y-%m-%d")
    if isinstance(val, float):
        if val.is_integer():
            return str(int(val))
        return f"{val:.6f}".rstrip("0").rstrip(".")
    text = re.sub(r"\s+", " ", str(val).strip()).replace("|", "｜")
    return text


def _extract_xlsx(raw: bytes) -> tuple[str, int]:
    from openpyxl import load_workbook

    try:
        wb = load_workbook(BytesIO(raw), read_only=True, data_only=True)
    except Exception as exc:
        raise DocumentIngestError(
            "Excel 文件损坏或不是有效的 .xlsx 格式（暂不支持旧版 .xls，请用 Excel/WPS 另存为 .xlsx）。"
        ) from exc

    sheets_md: list[str] = []
    sheet_count = 0
    total_chars = 0
    max_rows_per_sheet = 3000
    max_cols = 50
    try:
        for ws in wb.worksheets:
            rows: list[list[str]] = []
            max_used_col = 0
            for r_idx, raw_row in enumerate(ws.iter_rows(values_only=True), start=1):
                if r_idx > max_rows_per_sheet:
                    break
                cells = [_format_xlsx_cell(c) for c in list(raw_row)[:max_cols]]
                while cells and not cells[-1]:
                    cells.pop()
                if not any(cells):
                    continue
                max_used_col = max(max_used_col, len(cells))
                rows.append(cells)

            if not rows or max_used_col == 0:
                continue
            sheet_count += 1
            title = ws.title.strip() or f"工作表{sheet_count}"
            if max_used_col == 1:
                body_lines = [f"- {r[0]}" for r in rows if r and r[0]]
            else:
                padded = [r + [""] * (max_used_col - len(r)) for r in rows]
                header = padded[0]
                if not any(header):
                    header = [f"列{i}" for i in range(1, max_used_col + 1)]
                body_lines = [
                    "| " + " | ".join(header) + " |",
                    "| " + " | ".join(["---"] * max_used_col) + " |",
                ]
                for row in padded[1:]:
                    body_lines.append("| " + " | ".join(row) + " |")
            section = f"## 工作表：{title}\n\n" + "\n".join(body_lines)
            sheets_md.append(section)
            total_chars += len(section)
            if total_chars > MAX_TEXT_CHARS + 10_000:
                break
    finally:
        wb.close()

    if not sheets_md:
        raise DocumentIngestError("Excel 工作簿中未提取出有效文字内容，请检查工作表是否为空。")
    return "\n\n".join(sheets_md), sheet_count


def _collect_pptx_shape_blocks(shape: Any, title_shape_id: int | None, out: list[str]) -> None:
    if hasattr(shape, "shapes"):
        for child in shape.shapes:
            _collect_pptx_shape_blocks(child, title_shape_id, out)
        return
    if getattr(shape, "has_table", False):
        tbl = shape.table
        rows_md: list[str] = []
        for r_idx, row in enumerate(tbl.rows):
            cells = [re.sub(r"\s+", " ", c.text.strip()).replace("|", "｜") for c in row.cells]
            if not any(cells):
                continue
            rows_md.append("| " + " | ".join(cells) + " |")
            if r_idx == 0:
                rows_md.append("| " + " | ".join(["---"] * len(cells)) + " |")
        if rows_md:
            out.append("\n".join(rows_md))
        return
    if getattr(shape, "has_text_frame", False):
        if title_shape_id is not None and getattr(shape, "shape_id", None) == title_shape_id:
            return
        lines: list[str] = []
        for para in shape.text_frame.paragraphs:
            txt = re.sub(r"\s+", " ", para.text.strip())
            if not txt:
                continue
            lvl = int(getattr(para, "level", 0) or 0)
            lines.append(("  " * min(lvl, 3) + "- " + txt) if lvl > 0 else txt)
        if lines:
            out.append("\n".join(lines))


def _extract_pptx(raw: bytes) -> tuple[str, int]:
    from pptx import Presentation

    try:
        prs = Presentation(BytesIO(raw))
    except Exception as exc:
        raise DocumentIngestError(
            "PPT 文件损坏或不是有效的 .pptx 格式（暂不支持旧版 .ppt，请用 PowerPoint/WPS 另存为 .pptx）。"
        ) from exc

    slides_md: list[str] = []
    slide_count = len(prs.slides)
    if slide_count == 0:
        raise DocumentIngestError("PPT 文件不包含任何幻灯片。")

    for idx, slide in enumerate(prs.slides, start=1):
        title_shape = slide.shapes.title
        title_text = re.sub(r"\s+", " ", title_shape.text.strip()) if title_shape and title_shape.text else ""
        title_id = getattr(title_shape, "shape_id", None) if title_text else None
        heading = f"## 第 {idx} 页：{title_text}" if title_text else f"## 第 {idx} 页"

        blocks: list[str] = []
        for shape in slide.shapes:
            _collect_pptx_shape_blocks(shape, title_id, blocks)

        if getattr(slide, "has_notes_slide", False):
            notes_tf = slide.notes_slide.notes_text_frame
            notes_text = re.sub(r"\s+", " ", (notes_tf.text or "").strip()) if notes_tf else ""
            if notes_text:
                blocks.append(f"> 演讲备注：{notes_text}")

        if title_text or blocks:
            body = "\n\n".join(blocks)
            slides_md.append(f"{heading}\n\n{body}".strip() if body else heading)

    full_text = "\n\n".join(slides_md).strip()
    if len(re.sub(r"\s+", "", full_text)) < 10:
        raise DocumentIngestError(
            "PPT 中未提取出足够的可读文字（可能全为纯图片页面），请补充文字或转为文字版文档后上传。"
        )
    return full_text, slide_count


def extract_document_text(filename: str, raw_bytes: bytes) -> dict[str, Any]:
    """Validate, sanitize, and extract text content from an uploaded document."""
    if not raw_bytes:
        raise DocumentIngestError("上传的文件为空，请检查后重试。")
    if len(raw_bytes) > MAX_UPLOAD_BYTES:
        raise DocumentIngestError("文件超过 10 MB 大小上限，请拆分后再上传。")

    clean_name, ext, stored_name = sanitize_filename(filename)
    if ext in {".md", ".txt"}:
        text = _decode_text_bytes(raw_bytes)
        page_count = 0
    elif ext == ".docx":
        text, page_count = _extract_docx(raw_bytes)
    elif ext == ".pdf":
        text, page_count = _extract_pdf(raw_bytes)
    elif ext == ".xlsx":
        text, page_count = _extract_xlsx(raw_bytes)
    elif ext == ".pptx":
        text, page_count = _extract_pptx(raw_bytes)
    else:
        raise DocumentIngestError(f"暂不支持 {ext} 格式。")

    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if len(re.sub(r"\s+", "", text)) < 10:
        raise DocumentIngestError("文档提取出的有效正文过短（少于 10 字），无法入库。")
    if len(text) > MAX_TEXT_CHARS:
        raise DocumentIngestError(f"文档正文超过 {MAX_TEXT_CHARS:,} 字上限，请拆分后上传。")

    return {
        "filename": clean_name,
        "stored_name": stored_name,
        "file_ext": ext,
        "file_size": len(raw_bytes),
        "char_count": len(text),
        "page_count": page_count,
        "content_text": text,
    }


def _split_long_block(block: str, max_chars: int) -> list[str]:
    if len(block) <= max_chars:
        return [block]
    pieces: list[str] = []
    remaining = block
    while len(remaining) > max_chars:
        cut = max(
            remaining.rfind("。", 0, max_chars),
            remaining.rfind("\n", 0, max_chars),
            remaining.rfind("；", 0, max_chars),
            remaining.rfind(".", 0, max_chars),
        )
        if cut < max_chars // 3:
            cut = max_chars
        else:
            cut += 1
        part = remaining[:cut].strip()
        if part:
            pieces.append(part)
        remaining = remaining[cut:].strip()
    if remaining:
        pieces.append(remaining)
    return pieces


def preview_chunks(text: str, chunk_mode: str = "auto", max_preview: int = 8) -> dict[str, Any]:
    """Generate deterministic chunk previews before pushing to Dify."""
    mode = chunk_mode if chunk_mode in ALLOWED_CHUNK_MODES else "auto"
    max_chars = 800 if mode == "heading" else 600
    lines = text.splitlines()
    raw_chunks: list[str] = []

    if mode == "heading":
        current: list[str] = []
        for line in lines:
            stripped = line.strip()
            if stripped and _HEADING_RE.match(stripped) and current:
                section = "\n".join(current).strip()
                if section:
                    raw_chunks.extend(_split_long_block(section, max_chars))
                current = [line]
            else:
                current.append(line)
        tail = "\n".join(current).strip()
        if tail:
            raw_chunks.extend(_split_long_block(tail, max_chars))
    else:
        paragraphs = [p.strip() for p in re.split(r"\n{2,}", text) if p.strip()]
        buf = ""
        for para in paragraphs:
            if not buf:
                if len(para) > max_chars:
                    raw_chunks.extend(_split_long_block(para, max_chars))
                else:
                    buf = para
            elif len(buf) + len(para) + 2 <= max_chars:
                buf = f"{buf}\n\n{para}"
            else:
                raw_chunks.append(buf)
                if len(para) > max_chars:
                    raw_chunks.extend(_split_long_block(para, max_chars))
                    buf = ""
                else:
                    buf = para
        if buf:
            raw_chunks.append(buf)

    if not raw_chunks and text.strip():
        raw_chunks = [text.strip()[:max_chars]]

    preview = [
        {
            "index": idx,
            "chars": len(chunk),
            "excerpt": chunk[:260] + ("…" if len(chunk) > 260 else ""),
        }
        for idx, chunk in enumerate(raw_chunks[:max_preview], start=1)
    ]
    return {"chunk_mode": mode, "segment_count": len(raw_chunks), "chunks_preview": preview}


def _extract_json_object(raw_text: str) -> dict[str, Any]:
    text = (raw_text or "").strip()
    if not text:
        return {}
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end > start:
            try:
                parsed = json.loads(text[start : end + 1])
                return parsed if isinstance(parsed, dict) else {}
            except Exception:
                return {}
        return {}


def _heuristic_classify(filename: str, text: str) -> dict[str, Any]:
    """Deterministic keyword-based fallback classifier when Dify LLM workflow is unconfigured or offline."""
    sample = f"{filename}\n{text[:4000]}"
    rules: list[tuple[str, str, tuple[str, ...]]] = [
        ("fault_case", "aftersales_tech", ("报警码", "故障码", "故障排查", "排查步骤", "异常停机", "维修案例", "现场故障", "低水温报警", "高压报警")),
        ("equipment_manual", "aftersales_tech", ("热泵", "暖通", "光伏", "机组", "压缩机", "变频器", "技术参数", "设备手册", "维保手册", "说明书", "水泵")),
        ("operation_sop", "aftersales_tech", ("作业指导书", "操作规程", "SOP", "施工规范", "调试步骤", "安全操作", "巡检标准", "验收规范")),
        ("admin_notice", "general_policy", ("通知", "公告", "放假安排", "调休", "关于", "即日起", "全体员工")),
        ("admin_policy", "general_policy", ("考勤", "打卡", "请假", "年假", "事假", "病假", "加班", "旷工", "迟到", "奖惩", "管理制度", "员工手册", "出差")),
    ]
    best_type = "other_doc"
    best_tier = "general_policy"
    best_hits: list[str] = []
    for doc_type, tier, keywords in rules:
        hits = [kw for kw in keywords if kw.lower() in sample.lower()]
        if len(hits) > len(best_hits):
            best_hits = hits
            best_type = doc_type
            best_tier = tier

    first_line = next((line.lstrip("# ").strip() for line in text.splitlines() if line.strip()), filename)
    summary = f"{first_line[:60]}（全文约 {len(text):,} 字）"
    if best_hits:
        confidence = "高" if len(best_hits) >= 3 else "中"
        reason = f"命中关键特征词：{'、'.join(best_hits[:5])}"
    else:
        confidence = "低"
        reason = "未命中明显业务特征词，建议管理员人工核对后选择分类"
    return {
        "ai_doc_type": best_type,
        "ai_tier": best_tier,
        "ai_summary": summary,
        "ai_reason": reason,
        "ai_confidence": confidence,
        "ai_source": "heuristic",
    }


def _build_classification_excerpt(text: str) -> str:
    headings = [line.strip() for line in text.splitlines() if _HEADING_RE.match(line.strip())][:25]
    outline = "\n".join(headings)
    head = text[:2800]
    if outline:
        return f"【提取标题目录】\n{outline}\n\n【正文前段摘录】\n{head}"
    return head


async def classify_document(cfg: GatewaySettings, filename: str, text: str) -> dict[str, Any]:
    """Classify uploaded document via Dify Workflow (DeepSeek), falling back to local heuristics."""
    fallback = _heuristic_classify(filename, text)
    if not cfg.dify_classifier_api_key:
        return fallback

    doc_types_brief = json.dumps(
        [{"id": d["id"], "label": d["label"], "default_tier": d["default_tier"], "desc": d["desc"]} for d in DOC_TYPES],
        ensure_ascii=False,
    )
    payload = {
        "inputs": {
            "filename": filename,
            "excerpt": _build_classification_excerpt(text),
            "doc_types": doc_types_brief,
        },
        "response_mode": "blocking",
        "user": "hxl-admin-classifier",
    }
    try:
        async with httpx.AsyncClient(timeout=25.0, follow_redirects=False) as client:
            resp = await client.post(
                f"{cfg.dify_base_url}/workflows/run",
                headers={"Authorization": f"Bearer {cfg.dify_classifier_api_key}"},
                json=payload,
            )
            resp.raise_for_status()
            body = resp.json()
        outputs = (body.get("data") or {}).get("outputs") or {}
        raw_result = outputs.get("result") or outputs.get("text") or ""
        parsed = raw_result if isinstance(raw_result, dict) else _extract_json_object(str(raw_result))
        doc_type = str(parsed.get("doc_type") or "").strip()
        if doc_type not in DOC_TYPE_BY_ID:
            # Match by Chinese label if model returned label instead of id
            by_label = {d["label"]: d["id"] for d in DOC_TYPES}
            doc_type = by_label.get(doc_type, "")
        if doc_type not in DOC_TYPE_BY_ID:
            return fallback
        tier = str(parsed.get("suggested_tier") or DOC_TYPE_BY_ID[doc_type]["default_tier"]).strip()
        if tier not in ALLOWED_TIERS:
            tier = DOC_TYPE_BY_ID[doc_type]["default_tier"]
        confidence = str(parsed.get("confidence") or "中").strip()
        if confidence not in {"高", "中", "低"}:
            confidence = "中"
        summary = str(parsed.get("summary") or fallback["ai_summary"]).strip()[:200]
        reason = str(parsed.get("reason") or "由大模型综合标题与正文语义判别").strip()[:240]
        return {
            "ai_doc_type": doc_type,
            "ai_tier": tier,
            "ai_summary": summary,
            "ai_reason": reason,
            "ai_confidence": confidence,
            "ai_source": "dify_llm",
        }
    except Exception:
        return fallback


def _normalize_for_overlap(text: str) -> str:
    cleaned = re.sub(r"[（(]\s*p\.\s*\d+\s*[)）]", "", text, flags=re.IGNORECASE)
    cleaned = re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]", "", cleaned)
    return cleaned.lower()


def _shingles(norm_text: str, k: int = _SHINGLE_SIZE) -> set[str]:
    if not norm_text:
        return set()
    if len(norm_text) < k:
        return {norm_text}
    return {norm_text[i : i + k] for i in range(len(norm_text) - k + 1)}


def _is_heading_block(block: str) -> bool:
    stripped = block.strip()
    if not stripped or "\n" in stripped or len(stripped) > 65:
        return False
    if stripped.startswith("#"):
        return True
    return bool(_HEADING_RE.match(stripped)) and not stripped.endswith(("。", "；", ".", "！", "？"))


def _split_overlap_blocks(text: str) -> list[dict[str, Any]]:
    raw_blocks = [p.strip() for p in re.split(r"\n{2,}", text or "") if p.strip()]
    units: list[str] = []
    for block in raw_blocks:
        lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        if len(lines) > 1 and (
            _is_heading_block(lines[0])
            or len(block) > 350
            or sum(1 for ln in lines if _is_heading_block(ln)) >= 2
        ):
            units.extend(lines)
        else:
            units.append(block)
    out: list[dict[str, Any]] = []
    for idx, raw in enumerate(units):
        norm = _normalize_for_overlap(raw)
        is_heading = _is_heading_block(raw)
        substantive = (not is_heading) and len(norm) >= 18
        out.append(
            {
                "index": idx,
                "raw": raw,
                "norm": norm,
                "shingles": _shingles(norm) if substantive else set(),
                "is_heading": is_heading,
                "substantive": substantive,
            }
        )
    return out


def _extract_business_metrics(text: str) -> list[str]:
    cleaned = _REF_STRIP_RE.sub(" ", text or "")
    seen: list[str] = []
    for raw in _NUM_TOKEN_RE.findall(cleaned):
        norm = re.sub(r"\s+", "", raw).replace("％", "%")
        if norm not in seen:
            seen.append(norm)
    return seen


def _extract_diff_hint(new_text: str, old_text: str, sim: float) -> str:
    old_nums = _extract_business_metrics(old_text)
    new_nums = _extract_business_metrics(new_text)
    old_only = [n for n in old_nums if n not in new_nums]
    new_only = [n for n in new_nums if n not in old_nums]
    if old_only or new_only:
        old_str = "、".join(old_only[:4]) if old_only else "无"
        new_str = "、".join(new_only[:4]) if new_only else "无"
        return f"数值/标准差异：旧版「{old_str}」→ 新版「{new_str}」"
    if sim >= 0.90:
        return "正文与库内旧条款几乎完全一致（疑似直接重复）"
    ratio = difflib.SequenceMatcher(
        None,
        _normalize_for_overlap(old_text)[:400],
        _normalize_for_overlap(new_text)[:400],
    ).ratio()
    if ratio >= 0.88:
        return "条款表述与旧版高度一致，仅少量字词调整"
    return "主题与旧条款重合，部分措辞或适用条件有修订，建议人工核对"


def _iter_local_kb_files(cfg: GatewaySettings, tier: str) -> list[Path]:
    folder = _target_folder(cfg, tier)
    if not folder.is_dir():
        return []
    return [
        p
        for p in sorted(folder.glob("*.md"))
        if p.is_file() and not p.name.startswith("04_F08")
    ]


async def list_existing_kb_docs(
    cfg: GatewaySettings,
    tier: str,
    *,
    include_remote: bool = True,
) -> list[dict[str, Any]]:
    """List active documents in a target KB tier (combining local .md copies and remote Dify docs)."""
    docs_by_name: dict[str, dict[str, Any]] = {}
    for path in _iter_local_kb_files(cfg, tier):
        try:
            chars = len(path.read_text(encoding="utf-8"))
        except OSError:
            chars = 0
        docs_by_name[path.name] = {
            "name": path.name,
            "dify_id": "",
            "has_local": True,
            "has_remote": False,
            "is_core": tier == "general_policy" and path.name in CORE_PROTECTED_V1_DOCS,
            "char_count": chars,
        }

    cred = cfg.datasets.get(tier) if include_remote else None
    if cred and re.fullmatch(r"[a-zA-Z0-9_-]+", cred[0]):
        dataset_id, dataset_key = cred
        try:
            async with httpx.AsyncClient(
                base_url=cfg.dify_base_url,
                headers={"Authorization": f"Bearer {dataset_key}"},
                timeout=6.0,
                follow_redirects=False,
            ) as client:
                for page in range(1, 11):
                    resp = await client.get(
                        f"/datasets/{dataset_id}/documents",
                        params={"page": page, "limit": 100},
                    )
                    resp.raise_for_status()
                    batch = resp.json()
                    for item in batch.get("data") or []:
                        if item.get("archived") or item.get("enabled") is False:
                            continue
                        name = str(item.get("name") or "").strip()
                        if not name:
                            continue
                        rec = docs_by_name.setdefault(
                            name,
                            {
                                "name": name,
                                "dify_id": "",
                                "has_local": False,
                                "has_remote": False,
                                "is_core": tier == "general_policy" and name in CORE_PROTECTED_V1_DOCS,
                                "char_count": int(item.get("word_count") or 0),
                            },
                        )
                        rec["dify_id"] = str(item.get("id") or "")
                        rec["has_remote"] = True
                    if not batch.get("has_more"):
                        break
        except Exception:
            pass

    return sorted(docs_by_name.values(), key=lambda x: (not x["is_core"], x["name"]))


async def _fetch_remote_semantic_hits(
    cfg: GatewaySettings,
    tier: str,
    blocks: list[dict[str, Any]],
    skip_indices: set[int] | None = None,
) -> tuple[list[dict[str, Any]], bool]:
    """Scan substantive paragraphs against Dify /retrieve concurrently to catch semantic overlap."""
    cred = cfg.datasets.get(tier)
    if not cred or not re.fullmatch(r"[a-zA-Z0-9_-]+", cred[0]):
        return [], False
    skip = skip_indices or set()
    candidates = [b for b in blocks if b["substantive"] and b["index"] not in skip]
    if not candidates:
        return [], True
    scanned_all = len(candidates) <= _MAX_SEMANTIC_SCAN_BLOCKS
    scan_list = candidates[:_MAX_SEMANTIC_SCAN_BLOCKS]

    dataset_id, dataset_key = cred
    sem = asyncio.Semaphore(4)
    hits: list[dict[str, Any]] = []

    async def probe(client: httpx.AsyncClient, block: dict[str, Any]) -> dict[str, Any] | None:
        query = block["raw"][:260]
        async with sem:
            try:
                resp = await client.post(
                    f"/datasets/{dataset_id}/retrieve",
                    json={"query": query},
                )
                resp.raise_for_status()
                payload = resp.json()
            except Exception:
                return None
        best_hit: dict[str, Any] | None = None
        for rec in (payload.get("records") or [])[:3]:
            score = float(rec.get("score") or 0.0)
            if score < _SEMANTIC_DUP_THRESHOLD:
                continue
            seg = rec.get("segment") or {}
            doc = seg.get("document") or {}
            doc_name = str(doc.get("name") or "").strip()
            seg_content = str(seg.get("content") or "").strip()
            if not doc_name or not seg_content:
                continue
            diff_hint = _extract_diff_hint(block["raw"], seg_content, score)
            best_hit = {
                "block_index": int(block["index"]),
                "norm_len": len(block["norm"]),
                "score": score,
                "existing_doc": doc_name,
                "similarity_pct": min(99, round(score * 100)),
                "match_source": "semantic",
                "has_num_diff": diff_hint.startswith("数值/标准差异"),
                "default_drop": not diff_hint.startswith("数值/标准差异"),
                "new_excerpt": block["raw"][:200] + ("…" if len(block["raw"]) > 200 else ""),
                "existing_excerpt": seg_content[:200] + ("…" if len(seg_content) > 200 else ""),
                "diff_hint": diff_hint,
            }
            break
        return best_hit

    try:
        async with httpx.AsyncClient(
            base_url=cfg.dify_base_url,
            headers={"Authorization": f"Bearer {dataset_key}"},
            timeout=6.0,
            follow_redirects=False,
        ) as client:
            results = await asyncio.gather(*(probe(client, blk) for blk in scan_list))
        hits = [r for r in results if r is not None]
    except Exception:
        return [], False
    return hits, scanned_all


async def analyze_content_overlap(
    cfg: GatewaySettings,
    text: str,
    tier: str,
    stored_name: str = "",
    *,
    include_remote_semantic: bool = True,
) -> dict[str, Any]:
    """Compare uploaded document content against existing KB docs to detect duplicates and revisions."""
    target_tier = tier if tier in ALLOWED_TIERS else "general_policy"
    new_blocks = _split_overlap_blocks(text)
    substantive_blocks = [b for b in new_blocks if b["substantive"]]
    total_sub_chars = sum(len(b["norm"]) for b in substantive_blocks)

    local_files = _iter_local_kb_files(cfg, target_tier)
    exact_name_match = bool(stored_name and any(p.name == stored_name for p in local_files))

    corpus: list[dict[str, Any]] = []
    for path in local_files:
        try:
            raw_doc = path.read_text(encoding="utf-8")
        except OSError:
            continue
        doc_blocks = _split_overlap_blocks(raw_doc)
        doc_shingles: set[str] = set()
        for blk in doc_blocks:
            if blk["shingles"]:
                doc_shingles.update(blk["shingles"])
            elif len(blk["norm"]) >= _SHINGLE_SIZE:
                doc_shingles.update(_shingles(blk["norm"]))
        corpus.append(
            {
                "name": path.name,
                "norm_full": _normalize_for_overlap(raw_doc),
                "shingles": doc_shingles,
                "blocks": [b for b in doc_blocks if len(b["norm"]) >= 12],
            }
        )

    covered_chars_by_doc: dict[str, float] = {}
    matched_paras_by_doc: dict[str, int] = {}
    overall_covered_chars = 0.0
    duplicate_para_indices: list[int] = []
    pair_candidates: list[dict[str, Any]] = []

    for blk in substantive_blocks:
        p_shingles = blk["shingles"]
        p_norm = blk["norm"]
        if not p_shingles:
            continue
        best_sim = 0.0
        best_doc: dict[str, Any] | None = None
        for doc in corpus:
            if p_norm in doc["norm_full"]:
                sim = 1.0
            else:
                if not doc["shingles"]:
                    continue
                sim = len(p_shingles & doc["shingles"]) / len(p_shingles)
            if sim >= _PARA_MATCH_THRESHOLD:
                covered_chars_by_doc[doc["name"]] = covered_chars_by_doc.get(doc["name"], 0.0) + len(p_norm) * sim
                matched_paras_by_doc[doc["name"]] = matched_paras_by_doc.get(doc["name"], 0) + 1
            if sim > best_sim:
                best_sim = sim
                best_doc = doc

        if best_sim >= _PARA_MATCH_THRESHOLD and best_doc is not None:
            overall_covered_chars += len(p_norm) * best_sim
            is_dup = best_sim >= _PARA_DUP_THRESHOLD
            if is_dup:
                duplicate_para_indices.append(blk["index"])

            # Locate the single closest excerpt in best_doc for side-by-side display
            best_ex_text = ""
            best_ex_sim = -1.0
            for dblk in best_doc["blocks"]:
                d_shingles = dblk["shingles"] or _shingles(dblk["norm"])
                if not d_shingles:
                    continue
                if p_norm in dblk["norm"] or dblk["norm"] in p_norm:
                    ex_sim = 1.0
                else:
                    ex_sim = len(p_shingles & d_shingles) / max(1, len(p_shingles))
                if ex_sim > best_ex_sim:
                    best_ex_sim = ex_sim
                    best_ex_text = dblk["raw"]

            if best_ex_text:
                diff_hint = _extract_diff_hint(blk["raw"], best_ex_text, best_sim)
                pair_candidates.append(
                    {
                        "block_index": int(blk["index"]),
                        "existing_doc": best_doc["name"],
                        "similarity_pct": min(100, round(best_sim * 100)),
                        "match_source": "text",
                        "is_duplicate": is_dup,
                        "has_num_diff": diff_hint.startswith("数值/标准差异"),
                        "default_drop": is_dup and not diff_hint.startswith("数值/标准差异"),
                        "new_excerpt": blk["raw"][:200] + ("…" if len(blk["raw"]) > 200 else ""),
                        "existing_excerpt": best_ex_text[:200] + ("…" if len(best_ex_text) > 200 else ""),
                        "diff_hint": diff_hint,
                    }
                )

    text_dup_set = set(duplicate_para_indices)
    semantic_hits, semantic_scanned_all = (
        await _fetch_remote_semantic_hits(cfg, target_tier, new_blocks, skip_indices=text_dup_set)
        if include_remote_semantic
        else ([], False)
    )
    semantic_para_indices = [int(h["block_index"]) for h in semantic_hits]
    semantic_covered_chars = sum(int(h["norm_len"]) * float(h["score"]) for h in semantic_hits)

    # Combine non-overlapping text coverage and semantic-only coverage
    text_matched_block_indices = {int(p["block_index"]) for p in pair_candidates}
    extra_sem_chars = sum(
        int(h["norm_len"]) * float(h["score"])
        for h in semantic_hits
        if int(h["block_index"]) not in text_matched_block_indices
    )
    effective_covered_chars = overall_covered_chars + extra_sem_chars
    overall_overlap_pct = (
        min(100, round(100 * effective_covered_chars / total_sub_chars)) if total_sub_chars > 0 else 0
    )

    matched_docs: list[dict[str, Any]] = []
    for doc_name, cov in covered_chars_by_doc.items():
        pct = min(100, round(100 * cov / max(1, total_sub_chars)))
        if pct >= 8 or matched_paras_by_doc.get(doc_name, 0) >= 1:
            matched_docs.append(
                {
                    "doc_name": doc_name,
                    "overlap_pct": pct,
                    "matched_paragraphs": matched_paras_by_doc.get(doc_name, 0),
                    "match_source": "text",
                    "is_core": target_tier == "general_policy" and doc_name in CORE_PROTECTED_V1_DOCS,
                }
            )

    sem_by_doc: dict[str, list[dict[str, Any]]] = {}
    for hit in semantic_hits:
        sem_by_doc.setdefault(hit["existing_doc"], []).append(hit)
    existing_doc_names = {d["doc_name"] for d in matched_docs}
    for doc_name, doc_hits in sem_by_doc.items():
        if doc_name not in existing_doc_names:
            existing_doc_names.add(doc_name)
            top_score = max(h["similarity_pct"] for h in doc_hits)
            matched_docs.append(
                {
                    "doc_name": doc_name,
                    "overlap_pct": top_score,
                    "matched_paragraphs": len(doc_hits),
                    "match_source": "semantic",
                    "is_core": target_tier == "general_policy" and doc_name in CORE_PROTECTED_V1_DOCS,
                }
            )

    matched_docs.sort(key=lambda d: (d["overlap_pct"], d["matched_paragraphs"]), reverse=True)
    matched_docs = matched_docs[:5]

    # Build full per-paragraph flagged_items (text duplicates + semantic hits) for selective discard UI
    flagged_by_idx: dict[int, dict[str, Any]] = {}
    for p in pair_candidates:
        if p["is_duplicate"] or p["has_num_diff"]:
            flagged_by_idx[int(p["block_index"])] = {
                "block_index": int(p["block_index"]),
                "existing_doc": p["existing_doc"],
                "similarity_pct": p["similarity_pct"],
                "match_source": "text",
                "has_num_diff": bool(p["has_num_diff"]),
                "default_drop": bool(p["default_drop"]),
                "new_excerpt": p["new_excerpt"],
                "existing_excerpt": p["existing_excerpt"],
                "diff_hint": p["diff_hint"],
            }
    for hit in semantic_hits:
        bidx = int(hit["block_index"])
        if bidx not in flagged_by_idx:
            flagged_by_idx[bidx] = {
                "block_index": bidx,
                "existing_doc": hit["existing_doc"],
                "similarity_pct": hit["similarity_pct"],
                "match_source": "semantic",
                "has_num_diff": bool(hit["has_num_diff"]),
                "default_drop": bool(hit["default_drop"]),
                "new_excerpt": hit["new_excerpt"],
                "existing_excerpt": hit["existing_excerpt"],
                "diff_hint": hit["diff_hint"],
            }
    flagged_items = [flagged_by_idx[k] for k in sorted(flagged_by_idx)[:30]]

    # Prioritize numerical-diff pairs first, then highest-similarity text pairs, then semantic hits
    pair_candidates.sort(key=lambda p: (p["has_num_diff"], p["similarity_pct"]), reverse=True)
    top_pairs: list[dict[str, Any]] = []
    seen_pair_keys: set[tuple[str, str]] = set()
    for p in pair_candidates:
        key = (p["existing_doc"], p["new_excerpt"][:60])
        if key in seen_pair_keys:
            continue
        seen_pair_keys.add(key)
        top_pairs.append(
            {
                k: v
                for k, v in p.items()
                if k not in {"has_num_diff", "is_duplicate", "default_drop"}
            }
        )
        if len(top_pairs) >= 4:
            break
    for hit in semantic_hits:
        if len(top_pairs) >= 5:
            break
        key = (hit["existing_doc"], hit["new_excerpt"][:60])
        if key not in seen_pair_keys:
            seen_pair_keys.add(key)
            top_pairs.append(
                {
                    "block_index": hit["block_index"],
                    "existing_doc": hit["existing_doc"],
                    "similarity_pct": hit["similarity_pct"],
                    "match_source": "semantic",
                    "new_excerpt": hit["new_excerpt"],
                    "existing_excerpt": hit["existing_excerpt"],
                    "diff_hint": hit["diff_hint"],
                }
            )

    total_paras = len(substantive_blocks)
    dup_paras = len(duplicate_para_indices)
    sem_paras = len(semantic_para_indices)
    removable_indices = sorted(set(duplicate_para_indices) | set(semantic_para_indices))
    removable_paras = len(removable_indices)
    delta_paras = max(0, total_paras - removable_paras)
    _ = semantic_covered_chars

    if overall_overlap_pct >= 65 or (total_paras > 0 and delta_paras == 0):
        level = "high"
    elif overall_overlap_pct >= 15 or len(top_pairs) >= 1 or len(flagged_items) >= 1 or exact_name_match:
        level = "medium"
    else:
        level = "low"

    top_doc = matched_docs[0] if matched_docs else None
    top_doc_label = top_doc["doc_name"] if top_doc else ""
    if level == "high":
        summary = (
            f"与库内《{top_doc_label}》等文档高度重叠（约 {overall_overlap_pct}%，文本重复 {dup_paras} 段、语义相似 {sem_paras} 段，共 {total_paras} 段）。"
            "若属重复上传请放弃草稿；若包含新增内容可在下方勾选舍弃重复/相似段落，仅导入其余部分。"
        )
    elif level == "medium":
        if sem_paras > 0 and dup_paras == 0 and top_doc_label:
            summary = (
                f"检测到 {sem_paras}/{total_paras} 段与库内《{top_doc_label}》等语义高度相似，其余 {delta_paras} 段为新增内容。"
                "可直接勾选下方「舍弃重复/语义相似段落」，或在明细中逐段微调后仅导入其余部分。"
            )
        elif top_doc_label:
            summary = (
                f"与库内《{top_doc_label}》存在局部重叠（约 {overall_overlap_pct}%，文本重复 {dup_paras} 段、语义相似 {sem_paras} 段、其余新增 {delta_paras} 段）。"
                "可核对下方差异并勾选舍弃重复/相似段落，仅导入其余部分，或标注「生效日期与新规优先」。"
            )
        else:
            summary = "目标库已存在同名文档，请确认是否勾选覆盖更新。"
    else:
        summary = f"未发现与目标库现有文档存在明显内容重叠（重合度 {overall_overlap_pct}%），可直接审核入库。"

    return {
        "checked_tier": target_tier,
        "overlap_level": level,
        "overall_overlap_pct": overall_overlap_pct,
        "exact_name_match": exact_name_match,
        "total_paragraphs": total_paras,
        "duplicate_paragraphs": dup_paras,
        "semantic_paragraphs": sem_paras,
        "removable_paragraphs": removable_paras,
        "delta_paragraphs": delta_paras,
        "duplicate_para_indices": duplicate_para_indices,
        "semantic_para_indices": semantic_para_indices,
        "removable_para_indices": removable_indices,
        "semantic_scanned_all": semantic_scanned_all,
        "matched_docs": matched_docs,
        "matched_pairs": top_pairs,
        "flagged_items": flagged_items,
        "summary": summary,
    }


def build_deduplicated_text(
    text: str,
    overlap_report: dict[str, Any],
    *,
    dedup_mode: str = "drop_duplicates",
    drop_block_indices: list[int] | None = None,
) -> tuple[str, int, int]:
    """Drop verbatim duplicate, semantically similar, or admin-selected paragraphs while keeping headings for delta content."""
    if drop_block_indices is not None:
        dup_set = {int(i) for i in drop_block_indices}
    elif dedup_mode == "drop_similar":
        dup_set = set(int(i) for i in (overlap_report.get("duplicate_para_indices") or [])) | set(
            int(i) for i in (overlap_report.get("semantic_para_indices") or [])
        )
    else:
        dup_set = set(int(i) for i in (overlap_report.get("duplicate_para_indices") or []))

    blocks = _split_overlap_blocks(text)
    if not dup_set:
        substantive_cnt = sum(1 for b in blocks if b["substantive"])
        return text.strip(), substantive_cnt, 0

    kept_flags = [False] * len(blocks)
    dropped = 0
    kept_content = 0
    for idx, blk in enumerate(blocks):
        if blk["index"] in dup_set:
            dropped += 1
            continue
        if not blk["is_heading"]:
            kept_flags[idx] = True
            if blk["substantive"]:
                kept_content += 1

    # Keep a heading only if there is at least one kept non-heading block before the next heading
    for idx, blk in enumerate(blocks):
        if not blk["is_heading"]:
            continue
        for nxt in range(idx + 1, len(blocks)):
            if blocks[nxt]["is_heading"]:
                break
            if kept_flags[nxt]:
                kept_flags[idx] = True
                break

    kept_text = "\n\n".join(blk["raw"] for idx, blk in enumerate(blocks) if kept_flags[idx]).strip()
    if kept_content == 0 or len(_normalize_for_overlap(kept_text)) < 10:
        raise DocumentIngestError(
            "舍弃选中的重复/语义相似段落后，已无新增或变更内容可导入，建议直接点击「放弃草稿」。"
        )
    return kept_text, kept_content, dropped


def _compose_ingested_markdown(
    *,
    filename: str,
    doc_type_id: str,
    tier: str,
    chunk_mode: str,
    content_text: str,
    effective_date: str = "",
    priority_mode: bool = False,
    superseded_doc: str = "",
    dedup_dropped: int = 0,
) -> str:
    type_label = DOC_TYPE_BY_ID.get(doc_type_id, {}).get("label", doc_type_id)
    tier_label = TIER_LABELS.get(tier, tier)
    meta_parts = [f"文档来源：{filename}", f"文档类型：{type_label}", f"归属知识库：{tier_label}"]
    if effective_date:
        meta_parts.append(f"生效日期：{effective_date}")
    if superseded_doc:
        meta_parts.append(f"替代旧文档：{superseded_doc}")
    if dedup_dropped > 0:
        meta_parts.append(f"增量入库（已自动剔除 {dedup_dropped} 段重复条款）")
    header_lines = [f"> {' ｜ '.join(meta_parts)}"]
    if priority_mode:
        date_phrase = f"自 {effective_date} 起生效，" if effective_date else ""
        header_lines.append(
            f"> 效力说明：本文件为最新生效补充/修订规定（{date_phrase}若与历史制度或原《管理制度汇编》旧条款存在不一致，以本文件为准）。"
        )
    header = "\n".join(header_lines) + "\n\n"
    body = content_text.strip()
    if chunk_mode == "heading":
        # Normalize top Chinese chapter lines into '## ' so Dify custom separator aligns with preview
        normalized_lines: list[str] = []
        section_tag = ""
        if priority_mode:
            section_tag = f"> [新规优先{f' · 生效日期：{effective_date}' if effective_date else ''} · 与旧条款冲突时以本规定为准]"
        elif effective_date:
            section_tag = f"> [生效日期：{effective_date}]"
        for line in body.splitlines():
            stripped = line.strip()
            if stripped and _HEADING_RE.match(stripped) and not stripped.startswith("#"):
                normalized_lines.append(f"## {stripped}")
                if section_tag:
                    normalized_lines.append(section_tag)
            else:
                normalized_lines.append(line)
                if stripped.startswith("## ") and section_tag:
                    normalized_lines.append(section_tag)
        body = "\n".join(normalized_lines)
    return header + body + "\n"


def _dify_process_rule(chunk_mode: str) -> dict[str, Any]:
    if chunk_mode == "heading":
        return {
            "mode": "custom",
            "rules": {
                "pre_processing_rules": [
                    {"id": "remove_extra_spaces", "enabled": True},
                    {"id": "remove_urls_emails", "enabled": False},
                ],
                "segmentation": {
                    "separator": "\n## ",
                    "max_tokens": 800,
                },
            },
        }
    return {"mode": "automatic"}


def _target_folder(cfg: GatewaySettings, tier: str) -> Path:
    if tier == "general_policy":
        return cfg.kb_markdown_path.parent
    return cfg.project_root / "data" / "kb_v2"


async def _find_existing_dify_doc_id(
    client: httpx.AsyncClient,
    dataset_id: str,
    doc_name: str,
) -> str:
    for page in range(1, 21):
        resp = await client.get(
            f"/datasets/{dataset_id}/documents",
            params={"page": page, "limit": 100},
        )
        resp.raise_for_status()
        batch = resp.json()
        for item in batch.get("data") or []:
            if item.get("name") == doc_name and not item.get("archived"):
                return str(item["id"])
        if not batch.get("has_more"):
            break
    return ""


async def _find_all_dify_doc_ids(
    client: httpx.AsyncClient,
    dataset_id: str,
    doc_name: str,
) -> list[str]:
    """Locate every Dify document ID matching doc_name (including disabled/archived copies)."""
    ids: list[str] = []
    for page in range(1, 21):
        resp = await client.get(
            f"/datasets/{dataset_id}/documents",
            params={"page": page, "limit": 100},
        )
        resp.raise_for_status()
        batch = resp.json()
        for item in batch.get("data") or []:
            if item.get("name") == doc_name:
                doc_id = str(item.get("id") or "").strip()
                if doc_id and doc_id not in ids:
                    ids.append(doc_id)
        if not batch.get("has_more"):
            break
    return ids


def _archive_local_superseded_file(
    target_dir: Path,
    doc_name: str,
    *,
    reason: str = "superseded",
) -> str:
    candidate = (target_dir / doc_name).resolve()
    if candidate.parent != target_dir.resolve() or not candidate.is_file():
        return ""
    archive_dir = target_dir / ".archived"
    archive_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    tag = "deleted" if reason == "deleted" else "superseded"
    archived_path = archive_dir / f"{candidate.stem}_{tag}_{stamp}{candidate.suffix}"
    shutil.move(str(candidate), str(archived_path))
    return str(archived_path)


async def delete_kb_document(
    cfg: GatewaySettings,
    tier: str,
    doc_name: str,
) -> dict[str, Any]:
    """Delete a non-core KB document from remote Dify first, then archive the local .md copy."""
    if tier not in ALLOWED_TIERS:
        raise DocumentIngestError("请选择有效的知识库分类。")
    clean_name = (doc_name or "").strip()
    if (
        not clean_name
        or len(clean_name) > 200
        or any(sep in clean_name for sep in ("/", "\\", "..", "\x00"))
        or clean_name.startswith(".")
    ):
        raise DocumentIngestError("文档名称无效。")
    if is_protected_doc(tier, clean_name):
        raise DocumentIngestError(
            "系统核心底稿受保护，不可直接删除；如需更新请在「文档入库」使用覆盖更新。"
        )

    target_dir = _target_folder(cfg, tier)
    local_path = (target_dir / clean_name).resolve()
    local_exists = target_dir.is_dir() and local_path.parent == target_dir.resolve() and local_path.is_file()

    deleted_remote_count = 0
    cred = cfg.datasets.get(tier)
    if cred:
        dataset_id, dataset_key = cred
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", dataset_id):
            raise DocumentIngestError("目标 Dify 知识库 Dataset ID 格式无效。")
        async with httpx.AsyncClient(
            base_url=cfg.dify_base_url,
            headers={"Authorization": f"Bearer {dataset_key}"},
            timeout=25.0,
            follow_redirects=False,
        ) as client:
            remote_ids = await _find_all_dify_doc_ids(client, dataset_id, clean_name)
            if not remote_ids and not local_exists:
                raise FileNotFoundError(f"目标知识库中未找到文档「{clean_name}」。")
            for did in remote_ids:
                del_resp = await client.delete(
                    f"/datasets/{dataset_id}/documents/{quote(did, safe='')}"
                )
                if del_resp.status_code not in {200, 204, 404}:
                    del_resp.raise_for_status()
                deleted_remote_count += 1
    elif not local_exists:
        raise FileNotFoundError(f"目标知识库中未找到文档「{clean_name}」。")

    archived_path = ""
    if local_exists:
        archived_path = _archive_local_superseded_file(target_dir, clean_name, reason="deleted")

    return {
        "tier": tier,
        "name": clean_name,
        "deleted_remote_count": deleted_remote_count,
        "archived_local": bool(archived_path),
        "archived_path": archived_path,
    }


async def import_job_to_kb(
    cfg: GatewaySettings,
    job: dict[str, Any],
    *,
    final_doc_type: str,
    final_tier: str,
    chunk_mode: str,
    replace_existing: bool = False,
    dedup_mode: str = "keep_all",
    drop_block_indices: list[int] | None = None,
    effective_date: str = "",
    priority_mode: bool = False,
    supersede_doc_name: str = "",
) -> dict[str, Any]:
    """Persist cleaned Markdown locally and push to target Dify Knowledge Base."""
    if final_doc_type not in DOC_TYPE_BY_ID:
        raise DocumentIngestError("请选择有效的文档类型。")
    if final_tier not in ALLOWED_TIERS:
        raise DocumentIngestError("请选择有效的目标知识库。")
    if chunk_mode not in ALLOWED_CHUNK_MODES:
        raise DocumentIngestError("请选择有效的切分方式。")
    if dedup_mode not in ALLOWED_DEDUP_MODES:
        raise DocumentIngestError("请选择有效的去重模式。")
    clean_date = (effective_date or "").strip()
    if clean_date and not _EFFECTIVE_DATE_RE.match(clean_date):
        raise DocumentIngestError("生效日期格式须为 YYYY-MM-DD（例如 2026-12-23）。")

    stored_name = str(job["stored_name"])
    clean_supersede = (supersede_doc_name or "").strip()
    if clean_supersede:
        if any(sep in clean_supersede for sep in ("/", "\\", "..")) or clean_supersede.startswith("."):
            raise DocumentIngestError("要替换的旧文档名称无效。")
        if clean_supersede == stored_name:
            raise DocumentIngestError("旧文档与当前文件名相同，请直接勾选「覆盖同名旧文档」即可。")

    target_dir = _target_folder(cfg, final_tier)
    target_dir.mkdir(parents=True, exist_ok=True)
    target_file = target_dir / stored_name
    if target_file.exists() and not replace_existing:
        raise DocumentIngestError(
            f"目标知识库目录已存在同名文档「{stored_name}」，如需覆盖更新请勾选「覆盖同名旧文档」。"
        )

    raw_content = str(job["content_text"])
    dedup_dropped = 0
    if dedup_mode != "keep_all":
        if dedup_mode == "custom_drop" or drop_block_indices is not None:
            raw_content, _, dedup_dropped = build_deduplicated_text(
                raw_content,
                {},
                dedup_mode="custom_drop",
                drop_block_indices=drop_block_indices or [],
            )
        else:
            overlap = await analyze_content_overlap(
                cfg,
                raw_content,
                final_tier,
                stored_name=stored_name,
                include_remote_semantic=(dedup_mode == "drop_similar"),
            )
            raw_content, _, dedup_dropped = build_deduplicated_text(
                raw_content,
                overlap,
                dedup_mode=dedup_mode,
            )

    final_markdown = _compose_ingested_markdown(
        filename=str(job["filename"]),
        doc_type_id=final_doc_type,
        tier=final_tier,
        chunk_mode=chunk_mode,
        content_text=raw_content,
        effective_date=clean_date,
        priority_mode=bool(priority_mode),
        superseded_doc=clean_supersede,
        dedup_dropped=dedup_dropped,
    )

    cred = cfg.datasets.get(final_tier)
    if not cred:
        if cfg.production or cfg.auth_mode == "dingtalk":
            env_hint = (
                "DIFY_GENERAL_DATASET_ID / DIFY_GENERAL_DATASET_KEY"
                if final_tier == "general_policy"
                else "DIFY_AFTERSALES_DATASET_ID / DIFY_AFTERSALES_DATASET_KEY"
            )
            raise DocumentIngestError(
                f"目标知识库（{TIER_LABELS[final_tier]}）尚未配置远端 Dify 知识库凭证（{env_hint}），"
                "请先在 Dify 建好对应知识库并配置凭证后再正式导入。"
            )
        if clean_supersede:
            old_local = (target_dir / clean_supersede).resolve()
            if old_local.parent != target_dir.resolve() or not old_local.is_file():
                raise DocumentIngestError(f"目标知识库中未找到可替换的旧文档「{clean_supersede}」。")
        # Local mock/offline mode without Dify dataset credentials: save local .md copy cleanly
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=target_dir, delete=False) as out:
            out.write(final_markdown)
        os.replace(out.name, target_file)
        if clean_supersede:
            _archive_local_superseded_file(target_dir, clean_supersede)
        chunk_info = preview_chunks(final_markdown, chunk_mode)
        return {
            "status": "completed",
            "dify_document_id": "local_mock",
            "dify_batch": "",
            "completed_segments": chunk_info["segment_count"],
            "total_segments": chunk_info["segment_count"],
            "local_file": str(target_file),
            "superseded_doc": clean_supersede,
            "dedup_dropped": dedup_dropped,
            "effective_date": clean_date,
            "priority_mode": bool(priority_mode),
            "requires_baseline_reload": final_tier == "general_policy",
            "formula_reminder": final_tier == "general_policy" and final_doc_type == "admin_policy",
        }

    dataset_id, dataset_key = cred
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", dataset_id):
        raise DocumentIngestError("目标 Dify 知识库 Dataset ID 格式无效。")

    superseded_applied = ""
    async with httpx.AsyncClient(
        base_url=cfg.dify_base_url,
        headers={"Authorization": f"Bearer {dataset_key}"},
        timeout=30.0,
        follow_redirects=False,
    ) as client:
        existing_id = await _find_existing_dify_doc_id(client, dataset_id, stored_name)
        if existing_id and not replace_existing:
            raise DocumentIngestError(
                f"远端 Dify 知识库中已存在同名文档「{stored_name}」，如需覆盖更新请勾选「覆盖同名旧文档」。"
            )

        supersede_dify_id = ""
        if clean_supersede:
            supersede_dify_id = await _find_existing_dify_doc_id(client, dataset_id, clean_supersede)
            old_local_exists = (target_dir / clean_supersede).is_file()
            if not supersede_dify_id and not old_local_exists:
                raise DocumentIngestError(f"目标知识库中未找到可替换的旧文档「{clean_supersede}」。")

        payload = {
            "name": stored_name,
            "text": final_markdown,
            "indexing_technique": "high_quality",
            "doc_form": "text_model",
            "process_rule": _dify_process_rule(chunk_mode),
        }
        if existing_id:
            resp = await client.post(
                f"/datasets/{dataset_id}/documents/{quote(existing_id, safe='')}/update-by-text",
                json={"name": stored_name, "text": final_markdown, "process_rule": _dify_process_rule(chunk_mode)},
            )
        else:
            resp = await client.post(
                f"/datasets/{dataset_id}/document/create-by-text",
                json=payload,
            )
        resp.raise_for_status()
        data = resp.json()

        # Only remove superseded old doc AFTER Dify has accepted the new document
        if clean_supersede:
            if supersede_dify_id:
                del_resp = await client.delete(
                    f"/datasets/{dataset_id}/documents/{quote(supersede_dify_id, safe='')}"
                )
                if del_resp.status_code not in {200, 204, 404}:
                    del_resp.raise_for_status()
            superseded_applied = clean_supersede

    doc_obj = data.get("document") or {}
    doc_id = str(doc_obj.get("id") or existing_id or "")
    batch = str(data.get("batch") or "")
    indexing_status = str(doc_obj.get("indexing_status") or "indexing")

    # Write local .md copy only AFTER remote Dify accepted the document
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=target_dir, delete=False) as out:
        out.write(final_markdown)
    os.replace(out.name, target_file)
    if superseded_applied:
        _archive_local_superseded_file(target_dir, superseded_applied)

    status = "completed" if indexing_status == "completed" else "indexing"
    return {
        "status": status,
        "dify_document_id": doc_id,
        "dify_batch": batch,
        "completed_segments": 0,
        "total_segments": 0,
        "local_file": str(target_file),
        "superseded_doc": superseded_applied,
        "dedup_dropped": dedup_dropped,
        "effective_date": clean_date,
        "priority_mode": bool(priority_mode),
        "requires_baseline_reload": final_tier == "general_policy",
        "formula_reminder": final_tier == "general_policy" and final_doc_type == "admin_policy",
    }


async def sync_dify_job_status(cfg: GatewaySettings, job: dict[str, Any]) -> dict[str, Any]:
    """Query Dify batch indexing status for an in-flight ingestion job."""
    tier = str(job.get("final_tier") or "")
    batch = str(job.get("dify_batch") or "")
    cred = cfg.datasets.get(tier)
    if not cred or not batch:
        return {
            "status": job.get("status", "completed"),
            "completed_segments": int(job.get("completed_segments") or 0),
            "total_segments": int(job.get("total_segments") or 0),
            "error_message": str(job.get("error_message") or ""),
        }

    dataset_id, dataset_key = cred
    async with httpx.AsyncClient(
        base_url=cfg.dify_base_url,
        headers={"Authorization": f"Bearer {dataset_key}"},
        timeout=15.0,
        follow_redirects=False,
    ) as client:
        resp = await client.get(f"/datasets/{dataset_id}/documents/{quote(batch, safe='')}/indexing-status")
        resp.raise_for_status()
        payload = resp.json()

    entries = payload.get("data") or []
    entry = None
    doc_id = str(job.get("dify_document_id") or "")
    for item in entries:
        if doc_id and str(item.get("id") or "") == doc_id:
            entry = item
            break
    if entry is None and entries:
        entry = entries[0]
    if not entry:
        return {
            "status": job.get("status", "indexing"),
            "completed_segments": int(job.get("completed_segments") or 0),
            "total_segments": int(job.get("total_segments") or 0),
            "error_message": "",
        }

    raw_state = str(entry.get("indexing_status") or "indexing")
    completed = int(entry.get("completed_segments") or 0)
    total = int(entry.get("total_segments") or 0)
    err = str(entry.get("error") or "")
    if raw_state == "completed":
        status = "completed"
    elif raw_state in {"error", "paused"} or err:
        status = "failed"
    else:
        status = "indexing"
    return {
        "status": status,
        "completed_segments": completed,
        "total_segments": total,
        "error_message": err,
    }
