"""Eight-category labor-law compliance guardrail registry and detector (M4-01 / M4-02)."""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any


_LEGAL_PRIORITY_PREFIX = (
    "依据《管理制度汇编》1.2（p.3）“本手册若有与国家及当地政府的法律、法规相抵触的，"
    "以国家及当地政府的法律、法规为准”及 10.1（p.45）“国家、地方政府或本公司如有新颁布的政策规定与本手册相悖时，以前者为准”，"
)

_HR_ESCALATION_TEXT = (
    "本提示仅作制度条款与法定基线客观比对，AI 不出具正式法律意见或最终行政裁决；"
    "实际休假天数、薪酬结算或争议处置请与行政人事部核实确认。"
)


@dataclass(frozen=True)
class ComplianceGuardrail:
    """Structured 3-part labor-law compliance guardrail definition."""

    category: str
    title: str
    policy_clause_text: str
    legal_priority_and_baseline: str
    hr_escalation_notice: str = _HR_ESCALATION_TEXT

    def to_dict(self, extra_context: str = "") -> dict[str, Any]:
        """Serialize the guardrail into a 3-part dictionary."""
        baseline = self.legal_priority_and_baseline
        if extra_context:
            baseline = f"{baseline}（本次核算比对：{extra_context}）"
        return {
            "category": self.category,
            "title": self.title,
            "policy_text_with_page": self.policy_clause_text,
            "legal_priority_and_statutory_baseline": baseline,
            "hr_escalation_notice": self.hr_escalation_notice,
        }


GUARDRAIL_REGISTRY: dict[str, ComplianceGuardrail] = {
    "annual_leave_diff": ComplianceGuardrail(
        category="annual_leave_diff",
        title="年假天数口径差异合规护栏",
        policy_clause_text=(
            "《管理制度汇编》5.2.3.4（p.28）：公司年假按本司连续服务年限核定——"
            "满 1 年享 3 天，满 3 年享 5 天，满 5 年享 7 天；需提前 7 天申报，不可跨年。"
        ),
        legal_priority_and_baseline=(
            f"{_LEGAL_PRIORITY_PREFIX}《职工带薪年休假条例》按员工个人“社会累计工作年限”核定："
            "已满 1 年不满 10 年的年休假 5 天；已满 10 年不满 20 年的 10 天；已满 20 年的 15 天。"
        ),
    ),
    "overtime_rate": ComplianceGuardrail(
        category="overtime_rate",
        title="加班费倍率合规护栏",
        policy_clause_text=(
            "《管理制度汇编》5.1.3.1（p.24-25）：经审批的加班可安排补休或按制度标准 25 元/小时核算加班费。"
        ),
        legal_priority_and_baseline=(
            f"{_LEGAL_PRIORITY_PREFIX}《劳动法》第 44 条规定：工作日延长工作时间支付不低于工资 150% 的报酬；"
            "休息日安排工作又不能安排补休的支付不低于 200% 的报酬；法定休假日支付不低于 300% 的报酬。"
        ),
    ),
    "paternity_leave": ComplianceGuardrail(
        category="paternity_leave",
        title="护理假/陪产假天数合规护栏",
        policy_clause_text=(
            "《管理制度汇编》5.2.3.2（p.26）：公司制度写明符合条件男员工配偶护理假为 7 天。"
        ),
        legal_priority_and_baseline=(
            f"{_LEGAL_PRIORITY_PREFIX}《湖北省人口与计划生育条例》规定，符合法律法规规定生育的，"
            "除享受国家规定的产假外，增加产假 60 天，并给予其配偶护理假 15 天。"
        ),
    ),
    "maternity_condition": ComplianceGuardrail(
        category="maternity_condition",
        title="产假前置工龄/婚育条件合规护栏",
        policy_clause_text=(
            "《管理制度汇编》5.2.3.2（p.26）：制度写明“连续任职 1 年以上已婚员工”可申请产假"
            "（顺产 158 天、剖腹产 173 天），需提前 1 个月申请。"
        ),
        legal_priority_and_baseline=(
            f"{_LEGAL_PRIORITY_PREFIX}《女职工劳动保护特别规定》等国家法律法规规定，"
            "女职工依法享受法定产假不以在本单位连续任职满 1 年或已婚状态作为前置门槛。"
        ),
    ),
    "sick_leave_medical_period": ComplianceGuardrail(
        category="sick_leave_medical_period",
        title="病假辞退与法定医疗期合规护栏",
        policy_clause_text=(
            "《管理制度汇编》4.2/3.2.6（p.18）：连续病假 80 天或一年累计病假满 90 天以上"
            "或超过法定医疗期的予以辞退。"
        ),
        legal_priority_and_baseline=(
            f"{_LEGAL_PRIORITY_PREFIX}《企业职工患病或非因工负伤医疗期规定》依据实际工作年限及本单位工作年限"
            "给予 3 个月至 24 个月不等的法定医疗期，医疗期内不得仅因病假天数单方辞退，且病假工资不得低于当地最低工资标准的 80%。"
        ),
    ),
    "commute_work_injury": ComplianceGuardrail(
        category="commute_work_injury",
        title="上下班途中工伤认定合规护栏",
        policy_clause_text=(
            "《管理制度汇编》5.2.3.4（p.27）：制度写明上班骑电动车因个人疏忽发生事故按病假处理。"
        ),
        legal_priority_and_baseline=(
            f"{_LEGAL_PRIORITY_PREFIX}《工伤保险条例》第 14 条第 6 项规定：在上下班途中，"
            "受到非本人主要责任的交通事故或者城市轨道交通、客运轮渡、火车事故伤害的，应当认定为工伤；"
            "最终是否构成工伤以人社部门工伤认定结论及交警责任认定书为准。"
        ),
    ),
    "resignation_wage_withholding": ComplianceGuardrail(
        category="resignation_wage_withholding",
        title="离职暂扣工资合规护栏",
        policy_clause_text=(
            "《管理制度汇编》3.4.4 / 3.4.5.2（p.14-15）：规定离职未按要求完成工作交接或未办妥离职手续时暂扣/停发工资。"
        ),
        legal_priority_and_baseline=(
            f"{_LEGAL_PRIORITY_PREFIX}《工资支付暂行规定》第 9 条规定，劳动关系双方依法解除或终止劳动合同时，"
            "用人单位应在解除或终止劳动合同时一次付清劳动者工资，不得以交接未完成为由违法克扣或长期拖欠。"
        ),
    ),
    "double_fine": ComplianceGuardrail(
        category="double_fine",
        title="屡教不改翻倍罚款合规护栏",
        policy_clause_text=(
            "《管理制度汇编》6.2.9（p.37）：对于违纪行为屡教不改者，制度载明可给予加倍罚款处置。"
        ),
        legal_priority_and_baseline=(
            f"{_LEGAL_PRIORITY_PREFIX}根据现行劳动法及行政法规精神，企业内部管理制度原则上不得设定无法定依据的惩罚性现金罚款或任意翻倍扣薪，"
            "相关处罚条款在劳动仲裁或行政执法中存在较高的无效及退赔风险。"
        ),
    ),
}


_DETECTION_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("annual_leave_diff", ("年假", "年休假", "带薪休假", "社会工龄")),
    ("overtime_rate", ("加班费", "加班工资", "加班倍率")),
    ("paternity_leave", ("陪产假", "护理假", "配偶护理")),
    ("maternity_condition", ("产假", "剖腹产", "顺产", "孕期", "哺乳")),
    ("sick_leave_medical_period", ("医疗期", "连续病假", "病假辞退", "病假工资")),
    ("commute_work_injury", ("工伤", "交通事故", "车祸")),
    ("resignation_wage_withholding", ("暂扣工资", "停发工资", "离职交接", "压工资", "不发工资")),
    ("double_fine", ("加倍罚款", "翻倍罚款", "双倍罚款", "屡教不改")),
)


def build_guardrail(category: str, extra_context: str = "") -> dict[str, Any]:
    """Build a structured 3-part guardrail dictionary for a known category."""
    if category not in GUARDRAIL_REGISTRY:
        raise ValueError(f"Unknown compliance guardrail category: {category!r}")
    return GUARDRAIL_REGISTRY[category].to_dict(extra_context=extra_context)


def detect_guardrails_from_text(query: str) -> list[dict[str, Any]]:
    """Detect all matching labor-law guardrail categories from a user query string."""
    if not query:
        return []
    text = query.strip()
    matched: list[dict[str, Any]] = []
    seen: set[str] = set()
    for category, keywords in _DETECTION_RULES:
        if category in seen:
            continue
        probe_text = text.replace("陪产假", "") if category == "maternity_condition" else text
        context = (
            (category == "commute_work_injury" and re.search("上班|下班|通勤|电动车", text)
             and re.search("事故|撞|受伤|摔|负伤|伤害", text))
            or (category == "overtime_rate" and re.search("加班|周末|节假日|休息日", text)
                and re.search(r"(?<!\d)25\s*元|三倍|双倍|1\.5倍", text))
            or (category == "sick_leave_medical_period" and "病假" in text
                and re.search(r"(?:80|90)\s*天|辞退|解除", text))
        )
        if context or any(kw in probe_text for kw in keywords):
            matched.append(build_guardrail(category))
            seen.add(category)
    return matched
