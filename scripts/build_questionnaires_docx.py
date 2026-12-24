"""Generate clean, conversational questionnaire-style Word (.docx) docs for external coordination."""

from __future__ import annotations

from pathlib import Path

from docx import Document
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, nsmap, qn
from docx.shared import Cm, Pt, RGBColor


W14_NS = "http://schemas.microsoft.com/office/word/2010/wordml"
nsmap.setdefault("w14", W14_NS)


ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "docs" / "外发沟通问卷"
HR_DOCX = OUT_DIR / "行政人事部_几个制度细节请帮确认.docx"
DINGTALK_DOCX = OUT_DIR / "钉钉开通与售后资料_简单确认单.docx"

COLOR_NAVY = RGBColor(0x1B, 0x36, 0x5D)
COLOR_TEXT = RGBColor(0x22, 0x22, 0x22)
COLOR_MUTED = RGBColor(0x66, 0x66, 0x66)
FONT_NAME = "微软雅黑"


def _init_doc() -> Document:
    doc = Document()
    for section in doc.sections:
        section.page_width = Cm(21.0)
        section.page_height = Cm(29.7)
        section.top_margin = Cm(1.9)
        section.bottom_margin = Cm(1.9)
        section.left_margin = Cm(2.1)
        section.right_margin = Cm(2.1)

    normal = doc.styles["Normal"]
    normal.font.name = FONT_NAME
    normal.font.size = Pt(10.5)
    normal.font.color.rgb = COLOR_TEXT
    rpr = normal.element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rpr.append(rfonts)
    rfonts.set(qn("w:eastAsia"), FONT_NAME)
    rfonts.set(qn("w:ascii"), FONT_NAME)
    rfonts.set(qn("w:hAnsi"), FONT_NAME)
    setattr(doc, "_checkbox_seq", 100000)
    return doc


def _next_checkbox_id(doc: Document) -> int:
    seq = getattr(doc, "_checkbox_seq", 100000) + 1
    setattr(doc, "_checkbox_seq", seq)
    return seq


def _append_clickable_checkbox(doc: Document, paragraph) -> None:
    """Append a native clickable OOXML Word Content Control checkbox (w:sdt + w14:checkbox)."""
    cb_id = _next_checkbox_id(doc)
    sdt = parse_xml(
        f'<w:sdt {nsdecls("w")} xmlns:w14="{W14_NS}">'
        "  <w:sdtPr>"
        f'    <w:id w:val="{cb_id}"/>'
        "    <w14:checkbox>"
        '      <w14:checked w14:val="0"/>'
        '      <w14:checkedState w14:val="2611" w14:font="Segoe UI Symbol"/>'
        '      <w14:uncheckedState w14:val="2610" w14:font="Segoe UI Symbol"/>'
        "    </w14:checkbox>"
        "  </w:sdtPr>"
        "  <w:sdtContent>"
        "    <w:r>"
        "      <w:rPr>"
        '        <w:rFonts w:ascii="Segoe UI Symbol" w:eastAsia="Segoe UI Symbol" w:hAnsi="Segoe UI Symbol"/>'
        '        <w:sz w:val="22"/>'
        "      </w:rPr>"
        "      <w:t>☐</w:t>"
        "    </w:r>"
        "  </w:sdtContent>"
        "</w:sdt>"
    )
    paragraph._p.append(sdt)


def _add_title(doc: Document, text: str) -> None:
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(0)
    p.paragraph_format.space_after = Pt(8)
    run = p.add_run(text)
    run.font.name = FONT_NAME
    run.font.size = Pt(16)
    run.font.bold = True
    run.font.color.rgb = COLOR_NAVY


def _add_callout(doc: Document, text: str) -> None:
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(2)
    p.paragraph_format.space_after = Pt(12)
    p.paragraph_format.line_spacing = 1.35
    p_pr = p._p.get_or_add_pPr()
    shd = parse_xml(f'<w:shd {nsdecls("w")} w:fill="F2F6FA"/>')
    p_bdr = parse_xml(
        f'<w:pBdr {nsdecls("w")}>'
        '<w:left w:val="single" w:sz="18" w:space="8" w:color="1B365D"/>'
        '<w:top w:val="none"/><w:right w:val="none"/><w:bottom w:val="none"/>'
        "</w:pBdr>"
    )
    p_pr.append(shd)
    p_pr.append(p_bdr)
    run = p.add_run(text)
    run.font.size = Pt(10)
    run.font.color.rgb = COLOR_TEXT


def _add_section_heading(doc: Document, text: str) -> None:
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(10)
    p.paragraph_format.space_after = Pt(6)
    run = p.add_run(text)
    run.font.size = Pt(12)
    run.font.bold = True
    run.font.color.rgb = COLOR_NAVY


def _add_question(doc: Document, q_title: str, hint: str | None, options: list[str]) -> None:
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(7)
    p.paragraph_format.space_after = Pt(2)
    p.paragraph_format.keep_with_next = True
    run_q = p.add_run(q_title)
    run_q.font.bold = True
    run_q.font.size = Pt(10.5)
    run_q.font.color.rgb = COLOR_TEXT

    if hint:
        p_hint = doc.add_paragraph()
        p_hint.paragraph_format.left_indent = Cm(0.45)
        p_hint.paragraph_format.space_before = Pt(0)
        p_hint.paragraph_format.space_after = Pt(2)
        p_hint.paragraph_format.keep_with_next = True
        run_h = p_hint.add_run(hint)
        run_h.font.size = Pt(9.5)
        run_h.font.color.rgb = COLOR_MUTED

    for opt in options:
        p_opt = doc.add_paragraph()
        p_opt.paragraph_format.left_indent = Cm(0.45)
        p_opt.paragraph_format.space_before = Pt(1)
        p_opt.paragraph_format.space_after = Pt(2)
        p_opt.paragraph_format.line_spacing = 1.25
        parts = opt.split("☐")
        for idx, segment in enumerate(parts):
            if idx > 0:
                _append_clickable_checkbox(doc, p_opt)
            if segment:
                run_o = p_opt.add_run(segment)
                run_o.font.size = Pt(10)
                run_o.font.color.rgb = COLOR_TEXT


def build_hr_questionnaire() -> Path:
    doc = _init_doc()
    _add_title(doc, "关于《管理制度汇编》几个小细节的确认问卷")
    _add_callout(
        doc,
        "您好！为完善内部问答助手，请帮忙核对以下 8 项制度口径，并确认 4 份关联文件的收录范围。"
        "您可以勾选对应选项，或直接按题号和选项字母回复。谢谢！",
    )

    _add_section_heading(doc, "一、请确认以下 8 项制度口径")
    _add_question(
        doc,
        "Q1. 冬夏令时每年几号切换？",
        "（手册第 16 页写了冬季 9:00-17:30、夏季 8:30-17:30，没写切换日期）",
        [
            "☐ A. 5 月 1 日切夏令时，10 月 1 日切冬令时",
            "☐ B. 其他日期：夏令时 ____月____日，冬令时 ____月____日",
        ],
    )
    _add_question(
        doc,
        "Q2. 旷工半天或一天，按几倍日工资扣？",
        "（手册第 16、24 页没写扣薪倍数，请按公司现行口径确认）",
        [
            "☐ A. 按 1 倍日工资扣",
            "☐ B. 公司现行另有规定：________________",
        ],
    )
    _add_question(
        doc,
        "Q3. 每月漏卡的“1 次免罚”和“3 次补登上限”怎么算？",
        "（第 17、33 页同时写了每月 1 次免罚、补登上限 3 次、一月忘打卡 3 次书面警告）",
        [
            "（1）关系：☐ A. 1 次免罚算在 3 次上限里（每月共最多 3 次）　　☐ B. 分开算（1 次免罚 + 3 次补登 = 共 4 次）",
            "（2）警告计次：已经走流程补登通过的漏卡，算不算进“一月忘打卡 3 次书面警告”？",
            "　　☐ A. 不算（只算没补登的）　　☐ B. 算（只要漏卡就计次）",
        ],
    )
    _add_question(
        doc,
        "Q4. 出差 3~5 天到底由谁审批？",
        "（第 17 页原文写“5 天以内部门负责人批准，5 天以上（含 3 天）由公司总经理批准”，3~5 天前后有冲突）",
        [
            "☐ A. 不满 3 天部门负责人批，满 3 天（含 3 天）报总经理批（和事假、病假口径一致）",
            "☐ B. 5 天以内（含 5 天）部门负责人批，超过 5 天报总经理批",
        ],
    )
    _add_question(
        doc,
        "Q5. 违纪申诉期限按“7 个工作日”还是“7 个自然日”？",
        "（第 38 页同一条前面写“7 个工作日内”，后面紧接着写了“超过 7 日”）",
        [
            "☐ A. 统一按 7 个工作日　　☐ B. 统一按 7 个自然日",
        ],
    )
    _add_question(
        doc,
        "Q6. 第 37 页“屡教不改加倍罚款”这条，员工问到时助手怎么答比较稳妥？",
        None,
        [
            "☐ A. 不自动算翻倍罚款，客观说明条款并提醒具体以人事核定为准",
            "☐ B. 这条实际已不再执行，直接提示以最新通知为准",
        ],
    )
    _add_question(
        doc,
        "Q7. 第 43 页接电话规范写了“您好！兴明华商贸！”，是不是以前模板漏改了？",
        None,
        [
            "☐ A. 是的，统一改成“您好！武汉华兴隆！”（或指定标准用语：________________）",
            "☐ B. 暂保持原文本不动",
        ],
    )

    _add_question(
        doc,
        "Q8. 本次请 1 天事假，月累计达到 3.5 天，应由谁审批？",
        "此前已请 2.5 天事假，本次 3.5 小时按 1 天折算。请确认审批层级按本次还是月累计计算。",
        [
            "☐ A. 按本次 1 天，由部门负责人审批",
            "☐ B. 按月累计 3.5 天，报总经理审批",
            "☐ C. 另有规定，请补充 __________________________",
        ],
    )

    _add_section_heading(doc, "二、这 4 份手册里提到的外部文件，要不要一起放进问答助手？")
    _add_callout(
        doc,
        "暂未收录的资料，助手会提示员工向相应部门核实。",
    )
    external_items = [
        ("1. 《当年度薪酬制度》（年终奖怎么算、各职级薪资标准，第 29–30 页）", "☐ 放进去（提供电子版）　　☐ 暂不放（让找行政人事/财务）"),
        ("2. 《财务管理制度 / 差旅报销标准》（住宿、餐补上限，第 17 页）", "☐ 放进去（提供电子版）　　☐ 暂不放（让找财务部）"),
        ("3. 《员工岗位职责》（2024 年版，各岗位详细职责，第 7 页）", "☐ 放进去（提供电子版）　　☐ 暂不放（让找部门/行政人事）"),
        ("4. 《绩效考核细则》（月度/季度评分办法，第 16、32、40 页）", "☐ 放进去（提供电子版）　　☐ 暂不放（让找部门/行政人事）"),
    ]
    for title, opts in external_items:
        _add_question(doc, title, None, [opts])

    p_end = doc.add_paragraph()
    p_end.paragraph_format.space_before = Pt(12)
    run_end = p_end.add_run("其他需要补充说明的地方：____________________________________________________")
    run_end.font.size = Pt(10)
    run_end.font.color.rgb = COLOR_MUTED

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    doc.save(HR_DOCX)
    return HR_DOCX


def build_dingtalk_and_aftersales_questionnaire() -> Path:
    doc = _init_doc()

    # === Page 1: DingTalk Admin ===
    _add_title(doc, "钉钉内部应用开通小确认（给钉钉管理员）")
    _add_callout(
        doc,
        "管理员老师您好！公司内部 AI 知识助手准备接入钉钉工作台，员工点 1 个图标就能免登使用。"
        "只需开通最基本的【免登授权】和【通讯录只读权限】（仅查看员工在职状态和所属部门，用于离职自动停权和部门权限隔离，不修改任何数据也不读取薪酬）。",
    )

    _add_question(
        doc,
        "Q1. 麻烦新建 1 个企业内部微应用（建议名字：华兴隆 AI 知识协同平台），建好后把后台的 4 个参数发我：",
        "（即 CorpId、AgentId、AppKey、AppSecret）—— 请问大概什么时候方便帮开通？",
        [
            "☐ A. 这两天就可以",
            "☐ B. 本周内找时间处理",
            "☐ C. 需要先找领导确认一下，预计时间：________________",
        ],
    )
    _add_question(
        doc,
        "Q2. 能否顺手把这 1 个应用的“应用开发子管理员”权限开给我？",
        "（开启后我这边调回调地址、安全域名自己就能配，不用每次都麻烦您）",
        [
            "☐ A. 可以开通",
            "☐ B. 不太方便，后面需要配置时我再找您操作",
        ],
    )
    _add_question(
        doc,
        "Q3. 麻烦顺手建 1 个钉钉共享文件夹（方便行政和售后同事平时原样丢制度、技术文档），建在哪里最方便？",
        "（里面计划分“01_全员行政制度”和“02_售后与工程技术资料”两个子目录）",
        [
            "☐ A. 建在钉钉云盘共享目录",
            "☐ B. 建在钉钉知识库",
            "☐ C. 其他位置：________________",
        ],
    )

    p_dt_note = doc.add_paragraph()
    p_dt_note.paragraph_format.space_before = Pt(14)
    r_dt = p_dt_note.add_run("开通后回传凭证记录栏（管理员可顺手填在这里或直接钉钉发文字）：\nCorpId：____________　AgentId：____________　AppKey：____________　AppSecret：____________")
    r_dt.font.size = Pt(9.5)
    r_dt.font.color.rgb = COLOR_MUTED

    # Page break so Page 2 can be printed/screenshotted separately for After-Sales/Engineering
    doc.add_page_break()

    # === Page 2: After-Sales / Engineering ===
    _add_title(doc, "售后 / 工程技术资料收集小问卷（给工程 / 售后 / 研发负责人）")
    _add_callout(
        doc,
        "领导/同事您好！咱们内部知识助手在上线全员行政问答后，紧接着就会给工程和售后同事做专属板块"
        "（支持手机现场查设备故障码、查维保手册、快速生成现场故障处理摘要）。"
        "不需要大家专门整理排版，平时把现成文件原样丢进共享文件夹就行；系统做了严格的部门权限隔离，只有授权的工程/售后/研发同事能看到，其他部门查不到。",
    )

    _add_question(
        doc,
        "Q1. 下面哪些资料咱们手头已经有电子版，后续方便直接投喂进来？（可多选）",
        None,
        [
            "☐ 热泵 / 暖通 / 光伏设备说明书与常见故障代码表",
            "☐ 过往售后维修记录与典型现场排障案例",
            "☐ 工程安装规范、调试交付或维保巡检标准",
            "☐ 智慧能源一体化管控平台操作手册或常见问题",
            "☐ 其他常用资料：________________",
        ],
    )
    _add_question(
        doc,
        "Q2. 大概什么时候方便陆续把这些现成文件放到钉钉共享目录里？",
        "（哪怕先放几份最常用的也行，我们好提前安排入库测试）",
        [
            "☐ A. 这两周就能先放一批",
            "☐ B. 下个月前陆续放齐",
            "☐ C. 需要先找人汇总一下，预计时间：________________",
        ],
    )
    _add_question(
        doc,
        "Q3. 哪些部门的同事需要开通这个技术板块的查看权限？（可多选）",
        None,
        [
            "☐ 售后维保部　　☐ 工程部　　☐ 技术研发部",
            "☐ 其他需要开通的部门或人员：________________",
        ],
    )

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    doc.save(DINGTALK_DOCX)
    return DINGTALK_DOCX


if __name__ == "__main__":
    p1 = build_hr_questionnaire()
    p2 = build_dingtalk_and_aftersales_questionnaire()
    print(f"Generated HR docx: {p1}")
    print(f"Generated DingTalk/AfterSales docx: {p2}")
