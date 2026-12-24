"""Verification tests for questionnaire-style Word (.docx) coordination documents."""

from __future__ import annotations

from pathlib import Path

from docx import Document
from docx.oxml.ns import qn


ROOT = Path(__file__).resolve().parents[1]
DOCX_DIR = ROOT / "docs" / "外发沟通问卷"
HR_DOCX = DOCX_DIR / "行政人事部_几个制度细节请帮确认.docx"
DT_DOCX = DOCX_DIR / "钉钉开通与售后资料_简单确认单.docx"
W14_NS = "http://schemas.microsoft.com/office/word/2010/wordml"


def _read_docx_text(path: Path) -> str:
    doc = Document(path)
    parts = [p.text for p in doc.paragraphs if p.text.strip()]
    for tbl in doc.tables:
        for row in tbl.rows:
            for cell in row.cells:
                if cell.text.strip():
                    parts.append(cell.text.strip())
    return "\n".join(parts)


def test_questionnaire_docx_files_exist_and_readable() -> None:
    """Both questionnaire .docx files exist and contain expected plain-language questions."""
    assert HR_DOCX.exists() and HR_DOCX.stat().st_size > 15000
    assert DT_DOCX.exists() and DT_DOCX.stat().st_size > 15000

    hr_text = _read_docx_text(HR_DOCX)
    for token in (
        "Q1",
        "Q2",
        "Q3",
        "Q4",
        "Q5",
        "Q6",
        "Q7",
        "Q8",
        "月累计达到 3.5 天",
        "冬夏令时",
        "旷工半天或一天",
        "漏卡",
        "出差 3~5 天",
        "申诉期限",
        "加倍罚款",
        "兴明华商贸",
        "《当年度薪酬制度》",
        "《财务管理制度 / 差旅报销标准》",
        "《员工岗位职责》",
        "《绩效考核细则》",
    ):
        assert token in hr_text, f"Missing HR questionnaire token: {token!r}"

    dt_text = _read_docx_text(DT_DOCX)
    for token in (
        "CorpId",
        "AgentId",
        "AppKey",
        "AppSecret",
        "应用开发子管理员",
        "售后维保部",
        "部门权限隔离",
        "严格的部门权限隔离",
    ):
        assert token in dt_text, f"Missing DingTalk/AfterSales token: {token!r}"


def test_questionnaire_docx_has_zero_internal_or_budget_leakage() -> None:
    """Ensure external Word questionnaires contain zero internal IDs, Python jargon, or budget/skill remarks."""
    forbidden = ("F02", "F09", "M1-01", "预算", "ROI", "Python", "学习曲线")
    for path in (HR_DOCX, DT_DOCX):
        text = _read_docx_text(path)
        for bad in forbidden:
            assert bad not in text, f"Forbidden phrase {bad!r} leaked into {path.name}"


def test_questionnaire_docx_uses_real_clickable_checkbox_controls() -> None:
    """Every checkbox is a native w:sdt + w14:checkbox control with unique IDs and zero static boxes."""
    expected_min_counts = [(HR_DOCX, 20), (DT_DOCX, 15)]
    for path, min_count in expected_min_counts:
        doc = Document(path)
        # Zero static un-wrapped ☐ outside <w:sdt>
        for p in doc.paragraphs:
            assert "☐" not in p.text, f"Found un-wrapped static checkbox in {path.name}: {p.text}"

        body_xml = doc.element.body
        checkboxes = body_xml.findall(f".//{{{W14_NS}}}checkbox")
        assert len(checkboxes) >= min_count, f"Expected >= {min_count} checkboxes in {path.name}, got {len(checkboxes)}"

        sdt_ids: list[str] = []
        for cb in checkboxes:
            sdt_pr = cb.getparent()
            id_el = sdt_pr.find(qn("w:id"))
            assert id_el is not None
            val = id_el.get(qn("w:val"))
            assert val is not None
            sdt_ids.append(val)

            checked_state = cb.find(f"{{{W14_NS}}}checkedState")
            unchecked_state = cb.find(f"{{{W14_NS}}}uncheckedState")
            assert checked_state is not None and checked_state.get(f"{{{W14_NS}}}val") == "2611"
            assert unchecked_state is not None and unchecked_state.get(f"{{{W14_NS}}}val") == "2610"

        assert len(sdt_ids) == len(set(sdt_ids)), f"Duplicate checkbox w:id values in {path.name}"
