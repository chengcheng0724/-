"""Build V1 cleaned Markdown corpus (F08) from raw OCR + verified visual corrections."""

from __future__ import annotations

from pathlib import Path
import re


ROOT = Path(__file__).resolve().parents[1]
RAW_MD_PATH = ROOT / "data" / "raw" / "policy_ocr_raw.md"
KB_DIR = ROOT / "data" / "kb_v1"
OUT_MAIN_MD = KB_DIR / "01_武汉华兴隆管理制度汇编_V1清洗版.md"

FOOTER_RE = re.compile(r"^公司内部文件不得外传\s*\d+\s*/\s*45$")
CHAPTER_RE = re.compile(r"^(第[一二三四五六七八九十]+章)\s*(.+)$")
CLAUSE_START_RE = re.compile(
    r"^(?:(\d+(?:\.\d+)+)|([一二三四五六七八九十]+、)|([（(]\d+[）)])|(\d+\.)|([a-c]\))|(\*)|(- ))\s*(.*)$"
)

# Exact major X.Y section headers that become Markdown H2 (ideal Dify Parent Chunks)
MAJOR_H2_TITLES = {
    "2.1", "2.2", "2.3", "2.4",
    "3.1", "3.2", "3.3", "3.4", "3.5",
    "4.1", "4.2", "4.3", "4.4", "4.5", "4.6",
    "5.1", "5.2", "5.3",
    "6.1", "6.2", "6.3", "6.4",
    "7.1", "7.2", "7.3",
    "9.1", "9.2", "9.3",
}

# Exact X.Y.Z or special subheadings that become Markdown H3
H3_PREFIXES = {
    "5.1.1", "5.1.2", "5.1.3",
    "5.2.1", "5.2.2", "5.2.3", "5.2.3.1", "5.2.3.2", "5.2.3.3", "5.2.3.4-A", "5.2.3.4-B",
    "5.3.1", "5.3.2", "5.3.3", "5.3.4",
    "6.1.2", "6.2.4", "6.2.5", "6.2.6", "6.2.7",
    "7.2.1", "7.2.2", "7.2.3",
    "9.3.1", "9.3.2", "9.3.3",
}

H3_4_2_SHORT_TITLES = {
    "4.2-1.1": "工作时间",
    "4.2-2.1": "迟到",
    "4.2-2.2": "早退",
    "4.2-2.3": "离岗",
    "4.2-2.4": "旷工",
    "4.2-2.5": "漏卡、外出与出差",
    "4.2-3.1": "事假",
    "4.2-3.2": "病假",
    "4.2-3.3": "加班",
}

H3_WRAPPED_TITLES = {
    "6.2.5": "书面警告（扣当月20%绩效工资）适用情形",
    "6.2.6": "书面严重警告（扣当月全部绩效工资）适用情形",
    "6.2.7": "解除劳动关系及除名（不予补偿）适用情形",
}


def _parse_raw_pages(raw_text: str) -> dict[int, list[str]]:
    parts = re.split(r"<!-- PAGE (\d+) -->", raw_text)
    pages: dict[int, list[str]] = {}
    for i in range(1, len(parts), 2):
        page_num = int(parts[i])
        lines = parts[i + 1].splitlines()
        cleaned: list[str] = []
        for line in lines:
            s = line.strip()
            if not s or s.startswith("## [Page "):
                continue
            if FOOTER_RE.match(s):
                continue
            cleaned.append(s)
        pages[page_num] = cleaned
    return pages


def _apply_verified_page_fixes(pages: dict[int, list[str]]) -> dict[int, list[str]]:
    """Apply line/character fixes verified directly against 250-DPI PNG page scans."""
    fixed: dict[int, list[str]] = {}
    for p, lines in pages.items():
        new_lines = list(lines)

        if p == 1:
            new_lines = ["目录" if ln == "誉目" else ln for ln in new_lines]

        elif p == 4:
            rebuilt: list[str] = []
            for ln in new_lines:
                rebuilt.append(ln)
                if ln.endswith("GB/T45001:2020职业健康安"):
                    rebuilt.append("全管理体系的认证，并被政府认定为“高新技术企业”和“省级专精")
            new_lines = rebuilt

        elif p == 16:
            rebuilt = []
            for ln in new_lines:
                ln2 = ln.replace(
                    "8:30-12:00, 13;30-17；30（夏季）",
                    "8:30-12:00，13:30-17:30（夏季）[原件印作：13;30-17；30]",
                )
                if ln2.startswith("关于迟到、早退、离岗、旷工、漏卡、外出、出差的定义"):
                    ln2 = "二、" + ln2
                rebuilt.append(ln2)
            new_lines = rebuilt

        elif p == 17:
            new_lines = [
                ln.replace("30/元次", "30元/次 [原件印作：30/元次]")
                for ln in new_lines
            ]

        elif p == 21:
            new_lines = [
                ln.replace("私舞或教唆帮助他人营私舞弊", "私舞弊或教唆帮助他人营私舞弊")
                for ln in new_lines
            ]

        elif p == 22:
            new_lines = [
                ln.replace("对不起，打断你们的谈话。", "对不起，打断你们的谈话。”")
                if ln.endswith("打断你们的谈话。")
                else ln
                for ln in new_lines
            ]

        elif p == 43:
            rebuilt = []
            for ln in new_lines:
                if ln == "明华商贸！”":
                    rebuilt.append(
                        "9.1.3 打电话应以“您好”为开头，接听电话应先报“您好！兴明华商贸！”。"
                        " [待人事确认 F09 / 勘误：原件疑为模板残留“兴明华商贸”，建议改为“武汉华兴隆新能源科技有限公司”]"
                    )
                elif ln == "9.1.5拨错电话应道再挂电话。":
                    rebuilt.append("9.1.5 拨错电话应道歉再挂电话。")
                else:
                    rebuilt.append(ln)
            new_lines = rebuilt

        fixed[p] = new_lines
    return fixed


def _needs_space_between(left: str, right: str) -> bool:
    if not left or not right:
        return False
    return left[-1].isascii() and left[-1].isalnum() and right[0].isascii() and right[0].isalnum()


def _normalize_clause_number(num: str, in_4_2: bool, page: int) -> tuple[str, str]:
    """Resolve 4.2 and 5.2.3.4 numbering collisions while keeping original numbers searchable."""
    if in_4_2 and re.match(r"^(1|2|3)(\.\d+)*$", num):
        return f"4.2-{num}", f"[原条款号：4.2 下 {num}]"
    if num == "5.2.3.4":
        if page == 27:
            return "5.2.3.4-A", "[原条款号：5.2.3.4]"
        if page == 28:
            return "5.2.3.4-B", "[原条款号：5.2.3.4]"
    return num, ""


def build_clean_handbook() -> Path:
    if not RAW_MD_PATH.exists():
        raise FileNotFoundError(f"Missing raw OCR file: {RAW_MD_PATH}")

    raw_pages = _parse_raw_pages(RAW_MD_PATH.read_text(encoding="utf-8"))
    pages = _apply_verified_page_fixes(raw_pages)

    out_lines: list[str] = [
        "# 武汉华兴隆新能源科技有限公司《管理制度汇编》（V1 清洗校对版）",
        "",
        "> **文档元信息与检索规则说明**",
        "> - **实施日期**：2024 年 11 月 01 日起实施（`10.6` [页码：p.45]）",
        "> - **法律优先总原则**：本手册若有与国家及当地政府的法律、法规相抵触的，以国家及当地政府的法律、法规为准（`1.2` [页码：p.3]、`10.1` [页码：p.45]）",
        "> - **撞号规范说明**：原件 `4.2 考勤管理`（p.16–19）内部重编号为 `1.1`/`2.x`/`3.x`，及 `5.2.3.4`（p.27 工伤假 / p.28 年假）重号；本清洗版已规范为 `4.2-1.1`、`4.2-2.x`、`4.2-3.x` 与 `5.2.3.4-A`/`5.2.3.4-B`，并在旁保留 `[原条款号：...]` 与 `[页码：p.XX]`。",
        "",
        "---",
        "",
    ]

    # Page 1: Cover & TOC
    out_lines.append("## 封面与原件目录 [页码：p.1]")
    out_lines.append("")
    for ln in pages.get(1, []):
        out_lines.append(f"- {ln}" if ln not in ("武汉华兴隆新能源科技有限公司", "管理制度汇编", "目录") else f"**{ln}**  ")
    out_lines.append("")

    # Page 2: Welcome letter
    out_lines.append("## 欢迎辞 [页码：p.2]")
    out_lines.append("")
    welcome_lines = [ln for ln in pages.get(2, []) if ln != "欢迎辞"]
    out_lines.append("".join(welcome_lines) + " [页码：p.2]")
    out_lines.append("")

    # Pages 3..45: Main Chapters
    in_4_2 = False
    para_buffer: list[str] = []
    para_page: int = 3

    def flush_paragraph() -> None:
        nonlocal para_buffer
        if not para_buffer:
            return
        joined = ""
        for seg in para_buffer:
            if not joined:
                joined = seg
            elif _needs_space_between(joined, seg):
                joined += " " + seg
            else:
                joined += seg
        out_lines.append(joined)
        out_lines.append("")
        para_buffer = []

    for page in range(3, 46):
        lines = pages.get(page, [])
        for raw_ln in lines:
            ln = raw_ln.strip()
            if not ln:
                continue

            # Chapter title?
            chap_m = CHAPTER_RE.match(ln)
            if chap_m:
                flush_paragraph()
                in_4_2 = False
                out_lines.append(f"# {chap_m.group(1)} {chap_m.group(2).strip()} [页码：p.{page}]")
                out_lines.append("")
                continue

            # Check clause or structural marker (skip wrapped inline cross-references like "...第\n4.2考勤管理...")
            is_wrapped_xref = bool(para_buffer and para_buffer[-1].endswith(("第", "章", "按")))
            clause_m = None if is_wrapped_xref else CLAUSE_START_RE.match(ln)
            if clause_m:
                num_token = clause_m.group(1)
                if num_token:
                    rest = clause_m.group(8).strip()
                    if num_token == "4.2" and "考勤管理" in rest and len(rest) <= 10:
                        in_4_2 = True
                    elif num_token == "4.3":
                        in_4_2 = False

                    norm_num, orig_tag = _normalize_clause_number(num_token, in_4_2, page)
                    suffix_tags = f"{(' ' + orig_tag) if orig_tag else ''} [页码：p.{page}]"

                    if norm_num in MAJOR_H2_TITLES and len(rest) <= 24:
                        flush_paragraph()
                        out_lines.append(f"## {norm_num} {rest}{suffix_tags}")
                        out_lines.append("")
                        continue

                    if norm_num in H3_4_2_SHORT_TITLES:
                        flush_paragraph()
                        short_label = H3_4_2_SHORT_TITLES[norm_num]
                        out_lines.append(f"### {norm_num} {short_label}{suffix_tags}")
                        out_lines.append("")
                        para_page = page
                        para_buffer = [f"[p.{page}] **{norm_num}** {orig_tag} {rest}".strip()]
                        continue

                    if norm_num == "5.2.3":
                        flush_paragraph()
                        out_lines.append(f"### 5.2.3 福利假日 [页码：p.{page}]")
                        out_lines.append("")
                        para_page = page
                        para_buffer = [f"[p.{page}] **5.2.3** {rest}".strip()]
                        continue

                    if norm_num in H3_WRAPPED_TITLES:
                        flush_paragraph()
                        short_label = H3_WRAPPED_TITLES[norm_num]
                        out_lines.append(f"### {norm_num} {short_label}{suffix_tags}")
                        out_lines.append("")
                        para_page = page
                        para_buffer = [f"[p.{page}] **{norm_num}** {rest}".strip()]
                        continue

                    if norm_num in H3_PREFIXES:
                        flush_paragraph()
                        out_lines.append(f"### {norm_num} {rest}{suffix_tags}")
                        out_lines.append("")
                        continue

                    # Normal numbered clause -> new paragraph starting with normalized number
                    flush_paragraph()
                    para_page = page
                    prefix = f"**{norm_num}**"
                    if orig_tag:
                        prefix += f" {orig_tag}"
                    para_buffer = [f"[p.{page}] {prefix} {rest}" if rest else f"[p.{page}] {prefix}"]
                    continue

                # Non-decimal item marker (一、 / （1） / 1. / a) / * / - )
                flush_paragraph()
                para_page = page
                marker = (
                    clause_m.group(2)
                    or clause_m.group(3)
                    or clause_m.group(4)
                    or clause_m.group(5)
                    or clause_m.group(6)
                    or "- "
                )
                rest = clause_m.group(8).strip()
                if marker == "*":
                    marker = "- *"
                para_buffer = [f"[p.{page}] {marker} {rest}" if marker != "- " else f"[p.{page}] - {rest}"]
                continue

            # Continuation line across line wrap or page break
            if not para_buffer:
                para_page = page
                para_buffer = [f"[p.{page}] {ln}"]
            else:
                if page != para_page:
                    # Annotate page transition cleanly inside multi-page paragraph
                    para_buffer.append(f"（[接 p.{page}]）{ln}")
                    para_page = page
                else:
                    para_buffer.append(ln)

    flush_paragraph()

    KB_DIR.mkdir(parents=True, exist_ok=True)
    OUT_MAIN_MD.write_text("\n".join(out_lines), encoding="utf-8")
    return OUT_MAIN_MD


if __name__ == "__main__":
    out_path = build_clean_handbook()
    text = out_path.read_text(encoding="utf-8")
    print(f"Generated V1 cleaned handbook -> {out_path} ({len(text)} chars, {len(text.splitlines())} lines)")
