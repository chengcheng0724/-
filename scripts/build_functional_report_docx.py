"""Generate a formatted executive Word (.docx) functional completion & health report."""

from __future__ import annotations

from pathlib import Path
import re

from docx import Document
from docx.enum.table import WD_ALIGN_VERTICAL, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Cm, Pt, RGBColor

ROOT = Path(__file__).resolve().parents[1]
SRC_MD = ROOT / "docs" / "V1_功能完成与运行状态报告_20261222.md"
OUT_DOCX = ROOT / "docs" / "武汉华兴隆智能助手_功能完成与运行状态报告_20261222.docx"

FONT_NAME = "微软雅黑"
COLOR_PRIMARY = RGBColor(0x09, 0x4E, 0x4B)
COLOR_ACCENT = RGBColor(0x0F, 0x76, 0x6E)
COLOR_TEXT = RGBColor(0x22, 0x26, 0x29)
COLOR_MUTED = RGBColor(0x5E, 0x6B, 0x70)
COLOR_WARN = RGBColor(0x9A, 0x55, 0x13)
COLOR_WHITE = RGBColor(0xFF, 0xFF, 0xFF)

HEX_HEADER = "094E4B"
HEX_ZEBRA = "F3FAF8"
HEX_CALLOUT = "EAF6F3"
HEX_BORDER = "C9DFDA"


def _set_run_font(run, *, size: float = 9.5, bold: bool = False, color: RGBColor = COLOR_TEXT) -> None:
    run.font.name = FONT_NAME
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.color.rgb = color
    rpr = run._r.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rpr.append(rfonts)
    rfonts.set(qn("w:eastAsia"), FONT_NAME)
    rfonts.set(qn("w:ascii"), FONT_NAME)
    rfonts.set(qn("w:hAnsi"), FONT_NAME)


def _shade_cell(cell, hex_color: str) -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    tc_pr.append(parse_xml(f'<w:shd {nsdecls("w")} w:fill="{hex_color}"/>'))


def _set_cell_margins(cell, *, top: int = 90, bottom: int = 90, left: int = 120, right: int = 120) -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    tc_pr.append(
        parse_xml(
            f'<w:tcMar {nsdecls("w")}>'
            f'  <w:top w:w="{top}" w:type="dxa"/>'
            f'  <w:bottom w:w="{bottom}" w:type="dxa"/>'
            f'  <w:left w:w="{left}" w:type="dxa"/>'
            f'  <w:right w:w="{right}" w:type="dxa"/>'
            f"</w:tcMar>"
        )
    )


def _style_table_borders(table, hex_color: str = HEX_BORDER) -> None:
    tbl_pr = table._tbl.tblPr
    tbl_pr.append(
        parse_xml(
            f'<w:tblBorders {nsdecls("w")}>'
            f'  <w:top w:val="single" w:sz="6" w:space="0" w:color="{hex_color}"/>'
            f'  <w:bottom w:val="single" w:sz="8" w:space="0" w:color="{HEX_HEADER}"/>'
            f'  <w:left w:val="single" w:sz="4" w:space="0" w:color="{hex_color}"/>'
            f'  <w:right w:val="single" w:sz="4" w:space="0" w:color="{hex_color}"/>'
            f'  <w:insideH w:val="single" w:sz="4" w:space="0" w:color="{hex_color}"/>'
            f'  <w:insideV w:val="single" w:sz="4" w:space="0" w:color="{hex_color}"/>'
            f"</w:tblBorders>"
        )
    )


def _set_row_props(row, *, is_header: bool = False) -> None:
    tr_pr = row._tr.get_or_add_trPr()
    tr_pr.append(parse_xml(f'<w:cantSplit {nsdecls("w")}/>'))
    if is_header:
        tr_pr.append(parse_xml(f'<w:tblHeader {nsdecls("w")}/>'))


def _clean_md_text(raw: str) -> str:
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", raw)
    text = text.replace("`", "")
    return text.strip()


def _append_rich_runs(paragraph, text: str, *, size: float = 9.5, base_color: RGBColor = COLOR_TEXT) -> None:
    cleaned = _clean_md_text(text)
    parts = re.split(r"(\*\*[^*]+\*\*)", cleaned)
    for part in parts:
        if not part:
            continue
        is_bold = part.startswith("**") and part.endswith("**") and len(part) > 4
        val = part[2:-2] if is_bold else part
        run = paragraph.add_run(val)
        _set_run_font(run, size=size, bold=is_bold, color=base_color)


def _add_page_number_footer(section) -> None:
    footer = section.footer
    p = footer.paragraphs[0]
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r1 = p.add_run("第 ")
    _set_run_font(r1, size=8.5, color=COLOR_MUTED)
    fld1 = parse_xml(f'<w:fldSimple {nsdecls("w")} w:instr="PAGE"/>')
    p._p.append(fld1)
    r2 = p.add_run(" 页 / 共 ")
    _set_run_font(r2, size=8.5, color=COLOR_MUTED)
    fld2 = parse_xml(f'<w:fldSimple {nsdecls("w")} w:instr="NUMPAGES"/>')
    p._p.append(fld2)
    r3 = p.add_run(" 页")
    _set_run_font(r3, size=8.5, color=COLOR_MUTED)

    header = section.header
    hp = header.paragraphs[0]
    hp.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    hr = hp.add_run("武汉华兴隆企业内部 AI 知识与协同平台 · 功能完成与运行状态报告（2026-12-22）")
    _set_run_font(hr, size=8.5, color=COLOR_MUTED)


def _add_section_heading(doc: Document, text: str) -> None:
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(14)
    p.paragraph_format.space_after = Pt(6)
    p.paragraph_format.keep_with_next = True
    p_pr = p._p.get_or_add_pPr()
    p_pr.append(
        parse_xml(
            f'<w:pBdr {nsdecls("w")}>'
            f'  <w:bottom w:val="single" w:sz="10" w:space="4" w:color="{HEX_HEADER}"/>'
            f"</w:pBdr>"
        )
    )
    run = p.add_run(_clean_md_text(text))
    _set_run_font(run, size=13, bold=True, color=COLOR_PRIMARY)


def _add_sub_heading(doc: Document, text: str) -> None:
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(10)
    p.paragraph_format.space_after = Pt(4)
    p.paragraph_format.keep_with_next = True
    run = p.add_run(_clean_md_text(text))
    _set_run_font(run, size=10.5, bold=True, color=COLOR_ACCENT)


def _add_callout(doc: Document, text: str) -> None:
    tbl = doc.add_table(rows=1, cols=1)
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    cell = tbl.cell(0, 0)
    cell.width = Cm(17.2)
    _shade_cell(cell, HEX_CALLOUT)
    _set_cell_margins(cell, top=110, bottom=110, left=160, right=140)
    tc_pr = cell._tc.get_or_add_tcPr()
    tc_pr.append(
        parse_xml(
            f'<w:tcBorders {nsdecls("w")}>'
            f'  <w:top w:val="none"/><w:right w:val="none"/><w:bottom w:val="none"/>'
            f'  <w:left w:val="single" w:sz="18" w:space="0" w:color="{HEX_HEADER}"/>'
            f"</w:tcBorders>"
        )
    )
    p = cell.paragraphs[0]
    p.paragraph_format.space_before = Pt(0)
    p.paragraph_format.space_after = Pt(0)
    p.paragraph_format.line_spacing = 1.35
    _append_rich_runs(p, text, size=9.2, base_color=COLOR_PRIMARY)


def _column_widths_cm(headers: list[str]) -> list[float]:
    total = 17.2
    n = len(headers)
    if n == 4 and headers[0] == "统计维度":
        return [5.4, 2.2, 2.0, 7.6]
    if n == 4 and headers[0] == "编号":
        return [1.8, 4.0, 2.8, 8.6]
    if n == 5 and headers[0] == "编号":
        return [1.6, 3.0, 2.2, 5.2, 5.2]
    return [round(total / n, 2)] * n


def _add_table(doc: Document, headers: list[str], rows: list[list[str]]) -> None:
    tbl = doc.add_table(rows=len(rows) + 1, cols=len(headers))
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    tbl.autofit = False
    _style_table_borders(tbl)
    widths = _column_widths_cm(headers)

    hdr_row = tbl.rows[0]
    _set_row_props(hdr_row, is_header=True)
    for col_idx, h_text in enumerate(headers):
        cell = hdr_row.cells[col_idx]
        cell.width = Cm(widths[col_idx])
        cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
        _shade_cell(cell, HEX_HEADER)
        _set_cell_margins(cell, top=100, bottom=100, left=100, right=100)
        p = cell.paragraphs[0]
        p.paragraph_format.space_before = Pt(0)
        p.paragraph_format.space_after = Pt(0)
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER if col_idx in (0, 2) or h_text in ("完成情况", "完成率") else WD_ALIGN_PARAGRAPH.LEFT
        run = p.add_run(_clean_md_text(h_text))
        _set_run_font(run, size=9.2, bold=True, color=COLOR_WHITE)

    for r_idx, row_vals in enumerate(rows):
        row = tbl.rows[r_idx + 1]
        _set_row_props(row)
        zebra = r_idx % 2 == 1
        for col_idx, raw_val in enumerate(row_vals):
            cell = row.cells[col_idx]
            cell.width = Cm(widths[col_idx])
            cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
            if zebra:
                _shade_cell(cell, HEX_ZEBRA)
            _set_cell_margins(cell, top=80, bottom=80, left=100, right=100)
            p = cell.paragraphs[0]
            p.paragraph_format.space_before = Pt(0)
            p.paragraph_format.space_after = Pt(0)
            p.paragraph_format.line_spacing = 1.25
            clean_val = _clean_md_text(raw_val)
            if col_idx == 0 and headers[0] == "编号":
                p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            elif headers[col_idx] in ("状态", "当前状态", "完成情况", "完成率"):
                p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            color = COLOR_TEXT
            if "✅" in clean_val or "全绿通过" in clean_val:
                color = COLOR_ACCENT
            elif "🟡" in clean_val or "⏸" in clean_val:
                color = COLOR_WARN
            _append_rich_runs(p, raw_val, size=8.8, base_color=color)

    spacer = doc.add_paragraph()
    spacer.paragraph_format.space_before = Pt(0)
    spacer.paragraph_format.space_after = Pt(4)


def build_report_docx() -> Path:
    md_lines = SRC_MD.read_text(encoding="utf-8").splitlines()
    doc = Document()
    for section in doc.sections:
        section.page_width = Cm(21.0)
        section.page_height = Cm(29.7)
        section.top_margin = Cm(1.8)
        section.bottom_margin = Cm(1.8)
        section.left_margin = Cm(1.9)
        section.right_margin = Cm(1.9)
        _add_page_number_footer(section)

    normal = doc.styles["Normal"]
    normal.font.name = FONT_NAME
    normal.font.size = Pt(9.5)
    normal.font.color.rgb = COLOR_TEXT

    # Title block
    title_p = doc.add_paragraph()
    title_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    title_p.paragraph_format.space_before = Pt(2)
    title_p.paragraph_format.space_after = Pt(4)
    tr = title_p.add_run("武汉华兴隆企业内部 AI 知识与协同平台")
    _set_run_font(tr, size=17, bold=True, color=COLOR_PRIMARY)

    sub_p = doc.add_paragraph()
    sub_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    sub_p.paragraph_format.space_before = Pt(0)
    sub_p.paragraph_format.space_after = Pt(10)
    sr = sub_p.add_run("功能完成情况与线上运行状态验收报告")
    _set_run_font(sr, size=12.5, bold=True, color=COLOR_ACCENT)

    # Extract top metadata bullets before first '---'
    meta_rows: list[list[str]] = []
    idx = 0
    while idx < len(md_lines):
        line = md_lines[idx].strip()
        idx += 1
        if line == "---":
            break
        if line.startswith("- **") and "：" in line:
            k, v = line[2:].split("：", 1)
            meta_rows.append([_clean_md_text(k).replace("**", ""), _clean_md_text(v)])

    if meta_rows:
        meta_tbl = doc.add_table(rows=len(meta_rows), cols=2)
        meta_tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
        meta_tbl.autofit = False
        _style_table_borders(meta_tbl)
        for r_i, (k, v) in enumerate(meta_rows):
            row = meta_tbl.rows[r_i]
            _set_row_props(row)
            c0, c1 = row.cells[0], row.cells[1]
            c0.width, c1.width = Cm(3.4), Cm(13.8)
            _shade_cell(c0, HEX_CALLOUT)
            _set_cell_margins(c0, top=70, bottom=70, left=100, right=100)
            _set_cell_margins(c1, top=70, bottom=70, left=100, right=100)
            p0 = c0.paragraphs[0]
            p0.paragraph_format.space_before = p0.paragraph_format.space_after = Pt(0)
            r0 = p0.add_run(k)
            _set_run_font(r0, size=9.0, bold=True, color=COLOR_PRIMARY)
            p1 = c1.paragraphs[0]
            p1.paragraph_format.space_before = p1.paragraph_format.space_after = Pt(0)
            _append_rich_runs(p1, v, size=9.0)

    # Parse remaining Markdown body
    while idx < len(md_lines):
        raw = md_lines[idx]
        line = raw.strip()
        if not line or line == "---":
            idx += 1
            continue
        if line.startswith("## "):
            _add_section_heading(doc, line[3:])
            idx += 1
            continue
        if line.startswith("### "):
            _add_sub_heading(doc, line[4:])
            idx += 1
            continue
        if line.startswith("> "):
            quote_lines = []
            while idx < len(md_lines) and md_lines[idx].strip().startswith("> "):
                quote_lines.append(md_lines[idx].strip()[2:])
                idx += 1
            _add_callout(doc, " ".join(quote_lines))
            continue
        if line.startswith("|") and line.endswith("|"):
            tbl_lines = []
            while idx < len(md_lines) and md_lines[idx].strip().startswith("|"):
                tbl_lines.append(md_lines[idx].strip())
                idx += 1
            if len(tbl_lines) >= 2:
                headers = [c.strip() for c in tbl_lines[0].strip("|").split("|")]
                data_rows = []
                for tl in tbl_lines[2:]:
                    cells = [c.strip() for c in tl.strip("|").split("|")]
                    if len(cells) == len(headers):
                        data_rows.append(cells)
                _add_table(doc, headers, data_rows)
            continue
        if line.startswith("- ") or re.match(r"^\d+\.\s+", line):
            indent = len(raw) - len(raw.lstrip(" "))
            p = doc.add_paragraph()
            p.paragraph_format.left_indent = Cm(0.9 if indent >= 2 else 0.45)
            p.paragraph_format.first_line_indent = Cm(-0.35)
            p.paragraph_format.space_before = Pt(2)
            p.paragraph_format.space_after = Pt(3)
            p.paragraph_format.line_spacing = 1.3
            if line.startswith("- "):
                bullet = "◦ " if indent >= 2 else "• "
                content = line[2:]
            else:
                m = re.match(r"^(\d+\.\s+)(.*)$", line)
                bullet, content = (m.group(1), m.group(2)) if m else ("• ", line)
            br = p.add_run(bullet)
            _set_run_font(br, size=9.2, bold=True, color=COLOR_ACCENT)
            _append_rich_runs(p, content, size=9.2)
            idx += 1
            continue

        p = doc.add_paragraph()
        p.paragraph_format.space_before = Pt(2)
        p.paragraph_format.space_after = Pt(4)
        p.paragraph_format.line_spacing = 1.35
        _append_rich_runs(p, line, size=9.5)
        idx += 1

    OUT_DOCX.parent.mkdir(parents=True, exist_ok=True)
    doc.save(OUT_DOCX)
    return OUT_DOCX


if __name__ == "__main__":
    out = build_report_docx()
    print(f"DOCX_OK: {out} ({out.stat().st_size / 1024:.1f} KB)")
