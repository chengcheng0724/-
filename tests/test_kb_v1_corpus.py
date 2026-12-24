"""Quality and completeness tests for V1 cleaned knowledge base deliverables (F08)."""

from __future__ import annotations

from pathlib import Path
import re


KB_DIR = Path(__file__).resolve().parents[1] / "data" / "kb_v1"
MAIN_MD = KB_DIR / "01_武汉华兴隆管理制度汇编_V1清洗版.md"
LINK_MD = KB_DIR / "02_跨章联动规则矩阵.md"
BOUNDARY_MD = KB_DIR / "03_未入库外部制度边界声明.md"
REPORT_MD = KB_DIR / "04_F08校对与撞号映射报告.md"


def test_kb_v1_deliverables_exist() -> None:
    """All 4 F08 deliverables exist and are non-empty."""
    for path in (MAIN_MD, LINK_MD, BOUNDARY_MD, REPORT_MD):
        assert path.exists(), f"Missing deliverable: {path}"
        assert path.stat().st_size > 1000, f"Deliverable too small: {path}"


def test_clean_handbook_completeness_and_page_markers() -> None:
    """Cleaned handbook covers all 10 chapters, full length, zero headers/footers, and key pages."""
    text = MAIN_MD.read_text(encoding="utf-8")
    assert len(text) >= 12000

    for chap in ("第一章", "第二章", "第三章", "第四章", "第五章", "第六章", "第七章", "第八章", "第九章", "第十章"):
        assert f"# {chap}" in text, f"Missing chapter heading: {chap}"

    assert "公司内部文件不得外传" not in text

    key_pages = (3, 14, 16, 17, 18, 19, 24, 25, 26, 27, 28, 29, 30, 33, 37, 38, 41, 45)
    for page in key_pages:
        assert (f"[页码：p.{page}]" in text) or (f"[p.{page}]" in text), f"Missing page tag for p.{page}"


def test_clean_handbook_verified_numbers_and_ocr_fixes() -> None:
    """Critical highlighted numbers and visually caught OCR fixes are present."""
    text = MAIN_MD.read_text(encoding="utf-8")
    expected_tokens = (
        "30元",
        "50 元/次",
        "3小时",
        "25元/每小时",
        "200元",
        "158天",
        "173天",
        "20%",
        "全部绩效工资",
        "2024年11月01日",
        "省级专精特新企业",
        "9.1.3",
        "兴明华商贸",
        "9.1.5",
        "道歉再挂电话",
        "营私舞弊",
        "目录",
    )
    for token in expected_tokens:
        assert token in text, f"Missing verified token {token!r} in cleaned handbook"


def test_clause_collisions_normalized_without_duplicate_headings() -> None:
    """Normalized 4.2 and 5.2.3.4 IDs exist with [原条款号：...] and unique headings."""
    text = MAIN_MD.read_text(encoding="utf-8")
    for norm_id in ("4.2-1.1", "4.2-2.1.1", "4.2-3.1", "4.2-3.1.2", "5.2.3.4-A", "5.2.3.4-B"):
        assert norm_id in text, f"Missing normalized clause ID: {norm_id}"
    assert "[原条款号：" in text

    headings = [ln.strip() for ln in text.splitlines() if ln.startswith("#")]
    assert len(headings) == len(set(headings)), "Duplicate Markdown headings detected!"

    # Ensure wrapped inline citation to "4.2 考勤管理第2.4.2条" was not split into an H2 heading
    assert not any(re.match(r"^##\s+4\.2\s+考勤管理第2\.4\.2条", h) for h in headings)


def test_cross_chapter_and_boundary_docs_complete() -> None:
    """Cross-chapter matrix and external boundary declaration cover core items."""
    link_text = LINK_MD.read_text(encoding="utf-8")
    for token in ("6.2.5.2", "6.2.5.3", "6.2.6.1", "6.2.7.1", "5.3.2", "7.2.3.5", "1.2", "10.1"):
        assert token in link_text, f"Missing cross-chapter reference {token!r}"

    boundary_text = BOUNDARY_MD.read_text(encoding="utf-8")
    for doc_name in ("当年度薪酬制度", "财务管理制度", "员工岗位职责", "绩效考核"):
        assert doc_name in boundary_text, f"Missing external doc declaration: {doc_name!r}"
