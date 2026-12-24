"""Offline PDF rendering and RapidOCR extraction for the 45-page policy handbook."""

from __future__ import annotations

from collections import defaultdict
import json
from pathlib import Path
import re

import fitz  # pymupdf
from rapidocr_onnxruntime import RapidOCR


ROOT = Path(__file__).resolve().parents[1]
PDF_PATH = ROOT / "武汉华兴隆新能源科技有限公司管理制度汇编.pdf"
RAW_DIR = ROOT / "data" / "raw"
PAGES_DIR = RAW_DIR / "policy_pages"
RAW_MD_PATH = RAW_DIR / "policy_ocr_raw.md"
STATS_JSON_PATH = RAW_DIR / "policy_ocr_stats.json"

BOOK_TITLE_RE = re.compile(r"《[^《》\n]{2,40}》")


def _sort_and_merge_ocr_lines(ocr_result: list | None) -> tuple[list[str], list[float], list[dict]]:
    """Group OCR spans by y-coordinate and sort left-to-right within each line."""
    if not ocr_result:
        return [], [], []

    items: list[dict] = []
    for entry in ocr_result:
        box, text, score = entry[0], str(entry[1]).strip(), float(entry[2])
        if not text:
            continue
        xs = [pt[0] for pt in box]
        ys = [pt[1] for pt in box]
        items.append(
            {
                "x_min": min(xs),
                "y_center": (min(ys) + max(ys)) / 2.0,
                "height": max(1.0, max(ys) - min(ys)),
                "text": text,
                "score": score,
            }
        )

    items.sort(key=lambda it: (it["y_center"], it["x_min"]))

    rows: list[list[dict]] = []
    for item in items:
        if not rows:
            rows.append([item])
            continue
        last_row = rows[-1]
        avg_cy = sum(x["y_center"] for x in last_row) / len(last_row)
        avg_h = sum(x["height"] for x in last_row) / len(last_row)
        if abs(item["y_center"] - avg_cy) <= max(12.0, avg_h * 0.55):
            last_row.append(item)
        else:
            rows.append([item])

    merged_lines: list[str] = []
    scores: list[float] = []
    low_conf_lines: list[dict] = []

    for row in rows:
        row.sort(key=lambda it: it["x_min"])
        line_text = " ".join(it["text"] for it in row)
        min_score = min(it["score"] for it in row)
        avg_row_score = sum(it["score"] for it in row) / len(row)
        merged_lines.append(line_text)
        scores.append(avg_row_score)
        if min_score < 0.85:
            low_conf_lines.append(
                {
                    "text": line_text,
                    "min_score": round(min_score, 4),
                    "avg_score": round(avg_row_score, 4),
                }
            )

    return merged_lines, scores, low_conf_lines


def extract_all_pages(dpi: int = 250) -> None:
    if not PDF_PATH.exists():
        raise FileNotFoundError(f"Source PDF not found: {PDF_PATH}")

    PAGES_DIR.mkdir(parents=True, exist_ok=True)
    ocr = RapidOCR()
    doc = fitz.open(PDF_PATH)
    zoom = dpi / 72.0
    matrix = fitz.Matrix(zoom, zoom)

    md_parts: list[str] = [
        f"# 原始 OCR 提取：{PDF_PATH.name}\n",
        f"- 总页数：{len(doc)}\n- 渲染 DPI：{dpi}\n",
    ]
    per_page_stats: list[dict] = []
    low_confidence_pages: list[int] = []
    book_mentions: dict[str, list[int]] = defaultdict(list)

    try:
        for idx, page in enumerate(doc, start=1):
            png_path = PAGES_DIR / f"page_{idx:02d}.png"
            pix = page.get_pixmap(matrix=matrix, alpha=False)
            pix.save(png_path)

            result, _ = ocr(str(png_path))
            lines, scores, low_conf_lines = _sort_and_merge_ocr_lines(result)
            page_text = "\n".join(lines)
            avg_conf = round(sum(scores) / len(scores), 4) if scores else 0.0

            if avg_conf < 0.90:
                low_confidence_pages.append(idx)

            for match in BOOK_TITLE_RE.findall(page_text):
                if idx not in book_mentions[match]:
                    book_mentions[match].append(idx)

            per_page_stats.append(
                {
                    "page": idx,
                    "char_count": len(page_text),
                    "line_count": len(lines),
                    "avg_confidence": avg_conf,
                    "low_conf_lines": low_conf_lines,
                }
            )
            md_parts.append(f"\n<!-- PAGE {idx} -->\n## [Page {idx}]\n\n{page_text}\n")
    finally:
        doc.close()

    RAW_MD_PATH.write_text("\n".join(md_parts), encoding="utf-8")
    stats = {
        "source_pdf": PDF_PATH.name,
        "total_pages": len(per_page_stats),
        "dpi": dpi,
        "low_confidence_pages": low_confidence_pages,
        "external_doc_mentions": {k: v for k, v in sorted(book_mentions.items())},
        "pages": per_page_stats,
    }
    STATS_JSON_PATH.write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        f"Extracted {len(per_page_stats)} pages -> {RAW_MD_PATH} | "
        f"low_conf_pages={low_confidence_pages}"
    )


if __name__ == "__main__":
    extract_all_pages()
