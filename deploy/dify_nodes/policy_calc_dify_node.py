"""Auto-generated Dify Python Sandbox Code Node for 华兴隆制度核算与合规护栏.

Source: src/policy_calc/{config.py, guardrails.py, calculator.py}
Generator: scripts/build_dify_code_node.py (DO NOT EDIT MANUALLY).
"""

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from typing import Any, Iterable
import calendar
import json
import math
import re


# === Begin config.py ===
@dataclass(frozen=True)
class PolicyConfig:
    """Immutable configuration holding company policy constants and F09 pending items.

    All defaults reflect 《武汉华兴隆新能源科技有限公司管理制度汇编》(2024-11-01 实施)
    and 《武汉华兴隆企业内部问答助手规划方案》Page 3 Fig. 1.
    """

    # --- Core verified constants ---
    effective_date: str = "2024-11-01"  # 10.6 p.45
    workdays_per_month: float = 21.75  # 5.1.1 p.24
    standard_work_hours_per_day: float = 7.5  # 4.2/1.1 p.16
    statutory_work_hours_per_day: float = 8.0  # Statutory hourly wage denominator

    late_tier1_max_minutes: int = 30  # 4.2/2.1.1, 2.2.1 p.16
    late_tier1_fine: float = 30.0
    late_tier2_max_minutes_exclusive: int = 180  # 4.2/2.1.2, 2.2.2 p.16
    late_tier2_fine: float = 50.0
    late_absent_half_day_threshold_minutes: int = 180  # 4.2/2.1.3, 2.2.3 p.16

    missed_punch_fine: float = 30.0  # 4.2/2.5.1 p.17
    overtime_company_hourly_rate: float = 25.0  # 5.1.3.1 p.24-25

    written_warning_perf_deduction_pct: float = 20.0  # 6.2.5 p.33
    serious_warning_perf_deduction_pct: float = 100.0  # 6.2.6 p.34

    absent_termination_consecutive_days: float = 3.0  # 4.2/2.4.1 p.16-17
    absent_termination_annual_times: int = 5  # 4.2/2.4.1 p.16-17

    # --- F09 Pending HR-Confirmation Parameters (待人事确认参数) ---
    # F09-1: 冬夏令时切换日期 (4.2/1.1 p.16 未写具体切换月日)
    winter_schedule_start: str = "10-01"
    summer_schedule_start: str = "05-01"

    # F09-2: 旷工扣薪倍数 (默认 1.0 倍日工资，与规划方案 p.3 图 1 一致，避免违法多扣)
    absent_deduction_multiplier: float = 1.0

    # F09-3: 漏卡每月 1 次免罚机会与 3 次补登上限的包含/叠加关系 (4.2/2.5.1~2.5.3 p.17)
    missed_punch_free_quota: int = 1
    missed_punch_makeup_limit: int = 3
    missed_punch_free_included_in_makeup: bool = True

    # F09-4: 出差审批界线 ("5天以内"与"5天以上（含3天）"字面冲突, 4.2/2.5.5(1) p.17; 默认保守按 >=3 天报总经理)
    business_trip_gm_approval_min_days: float = 3.0

    # F09-5: 违纪申诉期限口径 ("7个工作日内" vs "超过7日", 6.4.2 p.38)
    appeal_deadline_days: int = 7
    appeal_deadline_unit: str = "workdays"

    # F09-6: 屡教不改翻倍罚款条款是否废止/仅作风险提示 (6.2.9 p.37)
    allow_double_fine_clause: bool = False


def get_pending_hr_confirmations(config: PolicyConfig | None = None) -> list[dict[str, Any]]:
    """Return structured metadata for the 6 F09 parameters awaiting HR confirmation."""
    cfg = config or PolicyConfig()
    return [
        {
            "id": "F09-1",
            "name": "冬夏令时切换日期",
            "clause": "4.2/1.1 (p.16)",
            "current_default": f"夏令时 {cfg.summer_schedule_start}，冬令时 {cfg.winter_schedule_start}",
            "note": "待人事确认：制度汇编仅写明冬/夏令时作息时间，未写明具体切换月日。",
        },
        {
            "id": "F09-2",
            "name": "旷工扣薪倍数",
            "clause": "4.2/2.4 & 5.1.1 (p.16-17, p.24)",
            "current_default": cfg.absent_deduction_multiplier,
            "note": "待人事确认：默认按 1.0 倍日工资扣除缺勤工资（与规划方案 p.3 图 1 一致，避免额外惩罚性扣薪法律风险）。",
        },
        {
            "id": "F09-3",
            "name": "漏卡免罚次数与补登上限关系",
            "clause": "4.2/2.5.1~2.5.3 (p.17)",
            "current_default": {
                "free_quota": cfg.missed_punch_free_quota,
                "makeup_limit": cfg.missed_punch_makeup_limit,
                "free_included_in_makeup": cfg.missed_punch_free_included_in_makeup,
            },
            "note": "待人事确认：每月 1 次免罚机会是否计入当月 3 次补登上限内。",
        },
        {
            "id": "F09-4",
            "name": "出差审批天数界线",
            "clause": "4.2/2.5.5(1) (p.17)",
            "current_default": f">={cfg.business_trip_gm_approval_min_days} 天报总经理审批",
            "note": "待人事确认：原文“5天以内”与“5天以上（含3天）”存在字面冲突，默认按保守口径 >=3 天报总经理审批。",
        },
        {
            "id": "F09-5",
            "name": "违纪申诉期限天数口径",
            "clause": "6.4.2 (p.38)",
            "current_default": f"{cfg.appeal_deadline_days} {cfg.appeal_deadline_unit}",
            "note": "待人事确认：同款中出现“7个工作日内”与“超过7日”两种表述，默认按 7 个工作日处理。",
        },
        {
            "id": "F09-6",
            "name": "屡教不改翻倍罚款条款处置",
            "clause": "6.2.9 (p.37)",
            "current_default": cfg.allow_double_fine_clause,
            "note": "待人事确认：默认关闭自动翻倍罚款（allow_double_fine_clause=False），仅触发劳动法合规预警并转交人事评估。",
        },
    ]
# === End config.py ===


# === Begin guardrails.py ===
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
# === End guardrails.py ===


# === Begin calculator.py ===
_DISCIPLINARY_LEVELS: tuple[str, ...] = (
    "verbal_warning",
    "written_warning",
    "serious_warning",
    "demerit",
    "dismissal",
)

_DISCIPLINARY_LABELS: dict[str, str] = {
    "verbal_warning": "口头警告",
    "written_warning": "书面警告",
    "serious_warning": "严重警告",
    "demerit": "记过",
    "dismissal": "除名（解除劳动关系）",
}

_DISCIPLINARY_ALIASES: dict[str, str] = {
    "verbal_warning": "verbal_warning",
    "verbal": "verbal_warning",
    "口头警告": "verbal_warning",
    "written_warning": "written_warning",
    "written": "written_warning",
    "书面警告": "written_warning",
    "serious_warning": "serious_warning",
    "serious": "serious_warning",
    "严重警告": "serious_warning",
    "demerit": "demerit",
    "记过": "demerit",
    "dismissal": "dismissal",
    "除名": "dismissal",
    "辞退": "dismissal",
    "double_fine_query": "double_fine_query",
}

_LEAVE_TYPE_ALIASES: dict[str, str] = {
    "事假": "事假",
    "personal": "事假",
    "personal_leave": "事假",
    "病假": "病假",
    "sick": "病假",
    "sick_leave": "病假",
    "年假": "年假",
    "年休假": "年假",
    "annual": "年假",
    "annual_leave": "年假",
    "婚假": "婚假",
    "marriage": "婚假",
    "marriage_leave": "婚假",
    "产假": "产假",
    "maternity": "产假",
    "maternity_leave": "产假",
    "护理假": "护理假",
    "陪产假": "护理假",
    "paternity": "护理假",
    "paternity_leave": "护理假",
    "丧假": "丧假",
    "bereavement": "丧假",
    "bereavement_leave": "丧假",
    "出差": "出差",
    "business_trip": "出差",
}

_OVERTIME_TYPE_ALIASES: dict[str, str] = {
    "weekday": "weekday",
    "工作日": "weekday",
    "平时": "weekday",
    "rest_day": "rest_day",
    "rest": "rest_day",
    "休息日": "rest_day",
    "周末": "rest_day",
    "statutory_holiday": "statutory_holiday",
    "holiday": "statutory_holiday",
    "法定节假日": "statutory_holiday",
    "节假日": "statutory_holiday",
}


def _evaluate_lateness_or_early(
    minutes_list: Iterable[float | int],
    kind_label: str,
    cfg: PolicyConfig,
) -> dict[str, Any]:
    """Evaluate late or early-leave occurrences uniformly against policy tiers."""
    cash_fine = 0.0
    absent_days = 0.0
    absent_events = 0
    valid_count = 0
    breakdown: list[dict[str, Any]] = []

    prefix = "4.2-2.1" if kind_label == "迟到" else "4.2-2.2"
    for raw_minutes in minutes_list:
        minutes = float(raw_minutes)
        if minutes <= 0:
            continue
        valid_count += 1
        if minutes <= cfg.late_tier1_max_minutes:
            cash_fine += cfg.late_tier1_fine
            breakdown.append(
                {
                    "type": kind_label,
                    "minutes": minutes,
                    "cash_fine": cfg.late_tier1_fine,
                    "absent_days": 0.0,
                    "clause": f"{prefix}.1 (p.16)",
                    "rule": f"<= {cfg.late_tier1_max_minutes} 分钟（{cfg.late_tier1_fine:.0f} 元/次）",
                }
            )
        elif minutes < cfg.late_tier2_max_minutes_exclusive:
            cash_fine += cfg.late_tier2_fine
            breakdown.append(
                {
                    "type": kind_label,
                    "minutes": minutes,
                    "cash_fine": cfg.late_tier2_fine,
                    "absent_days": 0.0,
                    "clause": f"{prefix}.2 (p.16)",
                    "rule": f"> {cfg.late_tier1_max_minutes} 分钟且 < 3 小时（{cfg.late_tier2_fine:.0f} 元/次）",
                }
            )
        else:
            absent_days += 0.5
            absent_events += 1
            breakdown.append(
                {
                    "type": kind_label,
                    "minutes": minutes,
                    "cash_fine": 0.0,
                    "absent_days": 0.5,
                    "clause": f"{prefix}.3 (p.16)",
                    "rule": ">= 3 小时（视为旷工半天，不叠加 50 元现金罚款）",
                }
            )

    return {
        "count": valid_count,
        "cash_fine": round(cash_fine, 2),
        "absent_days": round(absent_days, 2),
        "absent_events": absent_events,
        "breakdown": breakdown,
    }


def calc_attendance(
    base_salary: float | None = None,
    late_minutes_list: Iterable[float | int] = (),
    early_leave_minutes_list: Iterable[float | int] = (),
    missed_punch_count: int = 0,
    missed_punch_makeup_applied: int = 0,
    unauthorized_absent_days: float = 0.0,
    consecutive_absent_days: float = 0.0,
    prior_annual_absent_times: int = 0,
    workdays_in_month: float | None = None,
    config: PolicyConfig | None = None,
) -> dict[str, Any]:
    """Calculate attendance fines, absent-day wage deductions, and disciplinary alerts."""
    if base_salary is not None and base_salary <= 0:
        raise ValueError("base_salary must be positive")
    if missed_punch_count < 0 or missed_punch_makeup_applied < 0:
        raise ValueError("missed_punch counts cannot be negative")
    if unauthorized_absent_days < 0 or consecutive_absent_days < 0 or prior_annual_absent_times < 0:
        raise ValueError("absent counts cannot be negative")

    cfg = config or PolicyConfig()
    workdays = workdays_in_month if workdays_in_month is not None else cfg.workdays_per_month
    if workdays <= 0:
        raise ValueError("workdays_in_month must be positive")

    daily_wage = round(base_salary / workdays, 2) if base_salary is not None else None
    late_res = _evaluate_lateness_or_early(late_minutes_list, "迟到", cfg)
    early_res = _evaluate_lateness_or_early(early_leave_minutes_list, "早退", cfg)

    # Missed punch handling (4.2/2.5.1~2.5.3 p.17)
    effective_makeup = min(
        missed_punch_makeup_applied,
        missed_punch_count,
        cfg.missed_punch_makeup_limit,
    )
    unexcused_missed = max(0, missed_punch_count - effective_makeup)
    if cfg.missed_punch_free_included_in_makeup:
        remaining_cap = max(0, cfg.missed_punch_makeup_limit - effective_makeup)
        free_waived = min(unexcused_missed, cfg.missed_punch_free_quota, remaining_cap)
    else:
        free_waived = min(unexcused_missed, cfg.missed_punch_free_quota)

    fined_missed_punches = max(0, unexcused_missed - free_waived)
    missed_punch_fine_total = round(fined_missed_punches * cfg.missed_punch_fine, 2)

    current_absent_events = (
        late_res["absent_events"]
        + early_res["absent_events"]
        + (1 if unauthorized_absent_days > 0 else 0)
    )
    total_absent_days = round(
        late_res["absent_days"] + early_res["absent_days"] + unauthorized_absent_days,
        2,
    )
    absent_wage_deduction = 0.0
    if total_absent_days > 0:
        if daily_wage is None:
            raise ValueError("涉及旷工折薪，请补充月基本工资（元）")
        absent_wage_deduction = round(total_absent_days * daily_wage * cfg.absent_deduction_multiplier, 2)
    cash_fine_total = round(
        late_res["cash_fine"] + early_res["cash_fine"] + missed_punch_fine_total,
        2,
    )
    total_direct_deduction = round(cash_fine_total + absent_wage_deduction, 2)

    # Cross-chapter alerts
    cross_chapter_alerts: list[dict[str, Any]] = []
    late_warning = late_res["count"] >= 3
    missed_warning = missed_punch_count >= 3
    written_warning_triggered = late_warning or missed_warning
    perf_deduction_pct = cfg.written_warning_perf_deduction_pct if written_warning_triggered else 0.0

    if late_warning:
        cross_chapter_alerts.append(
            {
                "rule": "6.2.5.2 (p.33)",
                "level": "书面警告",
                "perf_deduction_pct": cfg.written_warning_perf_deduction_pct,
                "message": f"一月内迟到累计 {late_res['count']} 次（>=3次），触发书面警告一次，并扣减当月 20% 绩效工资。",
            }
        )
    if missed_warning:
        cross_chapter_alerts.append(
            {
                "rule": "6.2.5.2 (p.33)",
                "level": "书面警告",
                "perf_deduction_pct": cfg.written_warning_perf_deduction_pct,
                "message": f"一月内漏卡累计 {missed_punch_count} 次（>=3次），触发书面警告一次，并扣减当月 20% 绩效工资。",
            }
        )

    effective_consecutive_absent = max(consecutive_absent_days, unauthorized_absent_days)
    total_annual_absent_times = prior_annual_absent_times + current_absent_events
    termination_redline_triggered = (
        effective_consecutive_absent >= cfg.absent_termination_consecutive_days
        or total_annual_absent_times >= cfg.absent_termination_annual_times
    )
    if termination_redline_triggered:
        cross_chapter_alerts.append(
            {
                "rule": "4.2/2.4.1 (p.16-17)",
                "level": "旷工辞退红线预警",
                "perf_deduction_pct": 0.0,
                "message": (
                    f"触发旷工解除劳动合同红线（连续旷工 {effective_consecutive_absent} 天 / "
                    f"全年累计旷工 {total_annual_absent_times} 次；红线为连续 >=3 天或全年累计 >=5 次），"
                    "制度口径视为自愿离职/解除劳动合同。"
                ),
            }
        )

    pending_hr_notes: list[str] = []
    if total_absent_days > 0:
        pending_hr_notes.append(
            "F09-2 待人事确认：旷工暂按 1.0 倍日工资折算扣薪（与规划方案图 1 一致），避免惩罚性多扣引发法律风险。"
        )
    if missed_punch_count > 0:
        pending_hr_notes.append(
            "F09-3 待人事确认：每月 1 次免罚机会与 3 次补登上限的包含关系已按可配置参数计算。"
        )

    citations = [
        "4.2-2.1.1~2.1.3 迟到、4.2-2.2.1~2.2.3 早退（p.16）",
        "4.2-2.5 漏卡（p.17）",
    ]
    if total_absent_days:
        citations.append("5.1.1 日工资折算（p.24）")
    if termination_redline_triggered:
        citations.append("4.2-2.4.1 旷工解除劳动合同红线（p.16-17）")
    if written_warning_triggered:
        citations.append("6.2.5.2 考勤违纪书面警告与20%绩效扣减（p.33）")

    summary = f"现金罚款 {cash_fine_total:.2f} 元，"
    if total_absent_days:
        summary += f"日工资 {daily_wage:.2f} 元，旷工 {total_absent_days:g} 天扣薪 {absent_wage_deduction:.2f} 元，"
    summary += f"直接扣款合计 {total_direct_deduction:.2f} 元。"

    return {
        "module": "attendance",
        "summary": summary,
        "details": {
            "base_salary": round(base_salary, 2) if base_salary is not None else None,
            "workdays_in_month": workdays,
            "daily_wage": daily_wage,
            "late_count": late_res["count"],
            "early_leave_count": early_res["count"],
            "missed_punch_count": missed_punch_count,
            "missed_punch_effective_makeup": effective_makeup,
            "missed_punch_free_waived": free_waived,
            "missed_punch_fined_count": fined_missed_punches,
            "missed_punch_fine_total": missed_punch_fine_total,
            "cash_fine_total": cash_fine_total,
            "absent_days": total_absent_days,
            "absent_wage_deduction": absent_wage_deduction,
            "total_direct_deduction": total_direct_deduction,
            "written_warning_triggered": written_warning_triggered,
            "perf_deduction_pct": perf_deduction_pct,
            "termination_redline_triggered": termination_redline_triggered,
            "total_annual_absent_times": total_annual_absent_times,
            "breakdown": late_res["breakdown"] + early_res["breakdown"],
        },
        "cross_chapter_alerts": cross_chapter_alerts,
        "guardrails": [],
        "citations": citations,
        "pending_hr_notes": pending_hr_notes,
    }


def _calc_company_annual_leave_days(company_tenure_years: float) -> int:
    if company_tenure_years < 1.0:
        return 0
    if company_tenure_years < 3.0:
        return 3
    if company_tenure_years < 5.0:
        return 5
    return 7


def _calc_statutory_annual_leave_days(social_work_years: float) -> int:
    if social_work_years < 1.0:
        return 0
    if social_work_years < 10.0:
        return 5
    if social_work_years < 20.0:
        return 10
    return 15


def calc_leave_and_annual_leave(
    leave_type: str,
    days: float | None = None,
    hours: float | None = None,
    monthly_cumulative_days: float | None = None,
    annual_cumulative_sick_days: float = 0.0,
    continuous_sick_days: float = 0.0,
    company_tenure_years: float = 0.0,
    social_work_years: float = 0.0,
    is_c_section: bool = False,
    is_immediate_family: bool = True,
    config: PolicyConfig | None = None,
) -> dict[str, Any]:
    """Evaluate leave rules, hour-to-day conversion, approval chains, and statutory guardrails."""
    cfg = config or PolicyConfig()
    key = leave_type.strip().lower()
    normalized_type = _LEAVE_TYPE_ALIASES.get(leave_type.strip()) or _LEAVE_TYPE_ALIASES.get(key)
    if not normalized_type:
        raise ValueError(f"Unsupported leave_type: {leave_type!r}")

    if days is not None:
        if days < 0:
            raise ValueError("days cannot be negative")
        effective_days = float(days)
    elif hours is not None:
        if hours < 0:
            raise ValueError("hours cannot be negative")
        if hours == 0:
            effective_days = 0.0
        else:
            full_days = int(hours // cfg.standard_work_hours_per_day)
            rem = hours % cfg.standard_work_hours_per_day
            rem_days = 0.0 if rem == 0 else (0.5 if rem <= 3.0 else 1.0)
            effective_days = float(full_days + rem_days)
    else:
        effective_days = 0.0

    cum_days = float(monthly_cumulative_days) if monthly_cumulative_days is not None else effective_days
    cross_chapter_alerts: list[dict[str, Any]] = []
    guardrails: list[dict[str, Any]] = []
    citations: list[str] = []
    pending_hr_notes: list[str] = []
    details: dict[str, Any] = {
        "leave_type": normalized_type,
        "effective_days": effective_days,
        "monthly_cumulative_days": cum_days,
    }

    if normalized_type == "事假":
        approval_chain = "部门负责人审批" if effective_days < 3.0 else "报公司总经理审批"
        details.update(
            {
                "approval_chain": approval_chain,
                "advance_notice": "须提前 1 天在钉钉提交申请",
                "required_materials": ["钉钉事假审批单"],
                "written_warning_triggered": cum_days >= 3.0,
                "perf_deduction_pct": cfg.written_warning_perf_deduction_pct if cum_days >= 3.0 else 0.0,
                "zero_perf_and_commission": cum_days >= 10.0,
            }
        )
        citations.append("4.2/3.1 事假管理（p.18）")
        if cum_days >= 3.0:
            cross_chapter_alerts.append(
                {
                    "rule": "6.2.5.3 (p.33)",
                    "level": "书面警告",
                    "perf_deduction_pct": cfg.written_warning_perf_deduction_pct,
                    "message": f"一月内事假累计 {cum_days:g} 天（>=3天），触发书面警告一次并扣当月 20% 绩效工资。",
                }
            )
            citations.append("6.2.5.3 事假累计满3天书面警告（p.33）")
        if cum_days >= 10.0:
            cross_chapter_alerts.append(
                {
                    "rule": "4.2/3.1.2 (p.18)",
                    "level": "月度绩效与提成清零",
                    "perf_deduction_pct": 100.0,
                    "message": f"当月事假累计 {cum_days:g} 天（>=10天），当月无绩效及提成。",
                }
            )
        summary = f"事假折算 {effective_days:g} 天（当月累计 {cum_days:g} 天），审批链：{approval_chain}。"

    elif normalized_type == "病假":
        approval_chain = "部门负责人审批" if effective_days < 3.0 else "提交三甲病历及病假条印章，报总经理审批"
        annual_sick = annual_cumulative_sick_days if annual_cumulative_sick_days > 0 else effective_days
        cont_sick = continuous_sick_days if continuous_sick_days > 0 else effective_days
        details.update(
            {
                "approval_chain": approval_chain,
                "advance_notice": "因病急诊/请假应及时在钉钉报备并按期补齐凭证",
                "required_materials": [
                    "武汉市三级甲等医院有效诊断证明及加盖医院印章的病假条（4.2-3.2.1 p.18）",
                    "钉钉病假流程拍照上传病假单据附件；无有效证明按事假规定办理，否则视为旷工（4.2-3.2.3 p.18）",
                ],
                "annual_cumulative_sick_days": annual_sick,
                "continuous_sick_days": cont_sick,
            }
        )
        citations.extend([
            "4.2-3.2.1 病假医院证明要求（p.18）",
            "4.2-3.2.2 病假分级审批（p.18）",
            "4.2-3.2.3 病假单据上传与无证处理（p.18）",
        ])
        if annual_sick > 30.0:
            cross_chapter_alerts.append(
                {
                    "rule": "5.3.2 (p.29)",
                    "level": "年终奖资格预警",
                    "message": f"全年累计病假 {annual_sick:g} 天（>30天），按制度将不具备年终奖发放资格。",
                }
            )
            citations.append("5.3.2 年终奖病假上限（p.29）")
        if cont_sick >= 80.0 or annual_sick >= 90.0:
            guardrails.append(
                build_guardrail(
                    "sick_leave_medical_period",
                    extra_context=f"连续病假 {cont_sick:g} 天 / 全年累计病假 {annual_sick:g} 天",
                )
            )
            citations.extend(["1.2 法律法规优先（p.3）", "10.1 政策冲突处理（p.45）"])
        summary = f"病假 {effective_days:g} 天，审批链：{approval_chain}；须提供武汉市三甲医院有效证明及医院印章。"

    elif normalized_type == "年假":
        company_days = _calc_company_annual_leave_days(company_tenure_years)
        statutory_days = _calc_statutory_annual_leave_days(social_work_years)
        details.update(
            {
                "company_tenure_years": company_tenure_years,
                "social_work_years": social_work_years,
                "company_annual_leave_days": company_days,
                "statutory_annual_leave_days": statutory_days,
                "advance_notice": "提前 7 天申报，原则上不可跨年使用",
                "approval_chain": "部门负责人及人资/管理层按休假天数审批",
                "required_materials": ["钉钉年休假申请单"],
            }
        )
        citations.append("5.2.3.4 年假规定（p.28）")
        if statutory_days != company_days:
            guardrails.append(
                build_guardrail(
                    "annual_leave_diff",
                    extra_context=(
                        f"本司工龄 {company_tenure_years:g} 年对应公司口径 {company_days} 天；"
                        f"社会累计工龄 {social_work_years:g} 年对应法定口径 {statutory_days} 天"
                    ),
                )
            )
            citations.extend(["1.2 法律法规优先（p.3）", "10.1 政策冲突处理（p.45）"])
        summary = (
            f"年假核定：公司制度口径 {company_days} 天（本司工龄 {company_tenure_years:g} 年），"
            f"法定口径 {statutory_days} 天（社会累计工龄 {social_work_years:g} 年）。"
        )

    elif normalized_type == "婚假":
        details.update(
            {
                "entitled_days": 3,
                "advance_notice": "提前 1 周申请，须在结婚证登记日起 1 年内一次休完",
                "approval_chain": "部门负责人审批，总经理复核（>=3天）",
                "required_materials": ["结婚证原件/照片"],
            }
        )
        citations.append("5.2.3.1 婚假规定（p.26）")
        summary = "婚假标准 3 天，须提前 1 周申请并在领取结婚证 1 年内一次休完。"

    elif normalized_type == "产假":
        maternity_days = 173 if is_c_section else 158
        details.update(
            {
                "entitled_days": maternity_days,
                "is_c_section": is_c_section,
                "advance_notice": "提前 1 个月申请",
                "approval_chain": "部门负责人、行政人事部及总经理审批",
                "required_materials": ["医院生育/产检证明", "结婚证/生育登记材料"],
            }
        )
        citations.extend(["5.2.3.2 产假规定（p.26）", "1.2 法律法规优先（p.3）", "10.1 政策冲突处理（p.45）"])
        guardrails.append(
            build_guardrail(
                "maternity_condition",
                extra_context=f"{'剖腹产' if is_c_section else '顺产'}口径 {maternity_days} 天；法定产假无满1年工龄门槛",
            )
        )
        summary = f"产假公司标准为 {maternity_days} 天（{'剖腹产' if is_c_section else '顺产'}），须提前 1 个月申请。"

    elif normalized_type == "护理假":
        details.update(
            {
                "company_entitled_days": 7,
                "statutory_entitled_days": 15,
                "advance_notice": "提前申请报备",
                "approval_chain": "部门负责人及总经理审批（涉及法定 15 天须人资核定）",
                "required_materials": ["配偶生育证明", "结婚证"],
            }
        )
        citations.extend(["5.2.3.2 配偶护理假（p.26）", "1.2 法律法规优先（p.3）", "10.1 政策冲突处理（p.45）"])
        guardrails.append(
            build_guardrail(
                "paternity_leave",
                extra_context="公司制度写明 7 天 vs 《湖北省人口与计划生育条例》法定 15 天",
            )
        )
        summary = "护理假/陪产假：公司制度写明 7 天，湖北省法定基线为 15 天（已触发合规提示）。"

    elif normalized_type == "丧假":
        entitled_days = 3 if is_immediate_family else 1
        details.update(
            {
                "entitled_days": entitled_days,
                "is_immediate_family": is_immediate_family,
                "advance_notice": "及时在钉钉提交请假说明",
                "approval_chain": "部门负责人审批" if entitled_days < 3 else "部门负责人及总经理审批",
                "required_materials": ["亲属关系及死亡/火化证明"],
            }
        )
        citations.append("5.2.3.3 丧假规定（p.27）")
        summary = f"丧假（{'直系亲属' if is_immediate_family else '旁系亲属'}）为 {entitled_days} 天。"

    else:  # 出差
        gm_min = cfg.business_trip_gm_approval_min_days
        approval_chain = "部门负责人批准" if effective_days < gm_min else "报公司总经理批准"
        details.update(
            {
                "approval_chain": approval_chain,
                "business_trip_gm_approval_min_days": gm_min,
                "advance_notice": "出差前提交钉钉出差审批；超期未批按事假，连续超 3 天未批按旷工处理",
                "required_materials": ["钉钉出差审批单", "行程与差旅报销凭证"],
            }
        )
        citations.append("4.2/2.5.5 出差审批（p.17）")
        pending_hr_notes.append(
            f"F09-4 待人事确认：制度 4.2/2.5.5(1) 存在“5天以内”与“5天以上（含3天）”字面冲突，当前按保守口径 >= {gm_min:g} 天报总经理审批。"
        )
        summary = f"出差 {effective_days:g} 天，审批链：{approval_chain}（待人事最终确认 3~5 天界线）。"

    return {
        "module": "leave",
        "summary": summary,
        "details": details,
        "cross_chapter_alerts": cross_chapter_alerts,
        "guardrails": guardrails,
        "citations": citations,
        "pending_hr_notes": pending_hr_notes,
    }


def calc_overtime(
    hours: float,
    overtime_type: str = "weekday",
    base_salary: float | None = None,
    is_pre_approved: bool = True,
    is_personal_inefficiency: bool = False,
    is_weekday_travel_training_meeting: bool = False,
    config: PolicyConfig | None = None,
) -> dict[str, Any]:
    """Evaluate overtime eligibility, company flat-rate pay, and statutory rate guardrail."""
    if hours < 0:
        raise ValueError("hours cannot be negative")
    if base_salary is not None and base_salary <= 0:
        raise ValueError("base_salary must be positive when provided")

    cfg = config or PolicyConfig()
    raw_type = overtime_type.strip().lower()
    normalized_type = _OVERTIME_TYPE_ALIASES.get(overtime_type.strip()) or _OVERTIME_TYPE_ALIASES.get(raw_type)
    if not normalized_type:
        raise ValueError(f"Unsupported overtime_type: {overtime_type!r}")

    ineligible_reasons: list[str] = []
    if is_personal_inefficiency:
        ineligible_reasons.append("因个人工作效率低下或主观拖延延长工作时间，不计为加班（4.2/3.3.1 p.19）。")
    if is_weekday_travel_training_meeting and normalized_type == "weekday":
        ineligible_reasons.append("工作日出差、培训、开会超过 7.5 小时的部分，制度规定不计为加班（4.2/3.3.3 p.19）。")
    if not is_pre_approved:
        ineligible_reasons.append("未提前在钉钉申报并经部门主管签字、人资审核获批，不予认定加班（4.2/3.3.2 p.19 & 5.1.3.1 p.24-25）。")

    eligible = len(ineligible_reasons) == 0
    multipliers = {"weekday": 1.5, "rest_day": 2.0, "statutory_holiday": 3.0}
    multiplier = multipliers[normalized_type]

    details: dict[str, Any] = {
        "overtime_type": normalized_type,
        "hours": round(hours, 2),
        "eligible": eligible,
        "ineligible_reasons": ineligible_reasons,
        "company_hourly_rate": cfg.overtime_company_hourly_rate,
        "statutory_multiplier": multiplier,
        "comp_time_priority_note": "休息日加班可依法优先安排同等时间补休；无法补休则按法定 200% 标准对比参考。" if normalized_type == "rest_day" else None,
    }
    citations = ["4.2/3.3 加班认定条件（p.19）", "5.1.3.1 加班审批与 25 元/小时标准（p.24-25）"]
    guardrails: list[dict[str, Any]] = []

    if eligible:
        company_pay = round(hours * cfg.overtime_company_hourly_rate, 2)
        details["company_pay"] = company_pay
        extra = f"加班 {hours:g} 小时按公司 25 元/小时合 {company_pay:.2f} 元"
        if base_salary is not None:
            statutory_hourly_base = round(base_salary / cfg.workdays_per_month / cfg.statutory_work_hours_per_day, 2)
            statutory_pay_reference = round(statutory_hourly_base * multiplier * hours, 2)
            details["statutory_hourly_base"] = statutory_hourly_base
            details["statutory_pay_reference"] = statutory_pay_reference
            extra += (
                f"；按月薪 {base_salary:g} 元折算法定小时基数 {statutory_hourly_base:.2f} 元/小时 × "
                f"{multiplier:g} 倍合 {statutory_pay_reference:.2f} 元"
            )
        guardrails.append(build_guardrail("overtime_rate", extra_context=extra))
        citations.extend(["1.2 法律法规优先（p.3）", "10.1 政策冲突处理（p.45）"])
        summary = f"符合加班认定（{normalized_type} {hours:g} 小时）：公司标准核算 {company_pay:.2f} 元，并附法定倍率合规对比。"
    else:
        details["company_pay"] = 0.0
        summary = f"不符合加班认定条件（{'; '.join(ineligible_reasons)}），加班计薪为 0.00 元。"

    return {
        "module": "overtime",
        "summary": summary,
        "details": details,
        "cross_chapter_alerts": [],
        "guardrails": guardrails,
        "citations": citations,
        "pending_hr_notes": [],
    }


def _parse_date(value: date | str) -> date:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, str):
        return date.fromisoformat(value.strip())
    raise ValueError(f"Invalid date value: {value!r}")


def _add_months(d: date, months: int) -> date:
    """Add (or subtract) calendar months accurately without external dependencies."""
    total_months = (d.year * 12 + (d.month - 1)) + months
    year = total_months // 12
    month = (total_months % 12) + 1
    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, min(d.day, last_day))


def _normalize_disciplinary_level(raw: str) -> str:
    cleaned = raw.strip()
    mapped = _DISCIPLINARY_ALIASES.get(cleaned) or _DISCIPLINARY_ALIASES.get(cleaned.lower())
    if not mapped:
        raise ValueError(f"Unsupported disciplinary level/event_type: {raw!r}")
    return mapped


def calc_disciplinary_escalation(
    event_type: str,
    event_date: date | str,
    prior_records: Iterable[dict[str, Any]] = (),
    involve_double_fine: bool = False,
    config: PolicyConfig | None = None,
) -> dict[str, Any]:
    """Evaluate 12-month disciplinary escalation, >12m reset, and double-fine guardrails."""
    cfg = config or PolicyConfig()
    ev_date = _parse_date(event_date)
    raw_event = _normalize_disciplinary_level(event_type)
    is_double_fine_query = involve_double_fine or (raw_event == "double_fine_query")
    base_level = "written_warning" if raw_event == "double_fine_query" else raw_event

    date_1m_ago = _add_months(ev_date, -1)
    date_3m_ago = _add_months(ev_date, -3)
    date_12m_ago = _add_months(ev_date, -12)

    within_1m: list[dict[str, Any]] = []
    within_3m: list[dict[str, Any]] = []
    within_12m: list[dict[str, Any]] = []
    expired_over_12m: list[dict[str, Any]] = []

    for rec in prior_records:
        rec_date = _parse_date(rec["date"])
        if rec_date > ev_date:
            raise ValueError(f"Prior record date {rec_date} cannot be after event_date {ev_date}")
        rec_level = _normalize_disciplinary_level(str(rec["level"]))
        if rec_level == "double_fine_query":
            rec_level = "written_warning"
        item = {"level": rec_level, "date": rec_date.isoformat()}
        if rec_date < date_12m_ago:
            expired_over_12m.append(item)
        else:
            within_12m.append(item)
            if rec_date >= date_3m_ago:
                within_3m.append(item)
            if rec_date >= date_1m_ago:
                within_1m.append(item)

    resulting_level = base_level
    triggered_rules: list[str] = []
    citations = ["6.2.2 处分等级体系（p.32）", "6.2.3 & 6.3.8 12个月内累计升级/超12个月不累计（p.32, p.37）"]

    prior_1m_verbal = sum(1 for r in within_1m if r["level"] == "verbal_warning")
    prior_3m_written = sum(1 for r in within_3m if r["level"] == "written_warning")
    prior_12m_serious = sum(1 for r in within_12m if r["level"] == "serious_warning")

    if resulting_level == "verbal_warning" and prior_1m_verbal >= 1:
        resulting_level = "written_warning"
        triggered_rules.append("6.2.5.1 (p.33)：1 个月内累计 2 次口头警告，升级为书面警告并扣当月 20% 绩效。")
        citations.append("6.2.5.1 1个月2次口头警告升级书面警告（p.33）")

    if resulting_level == "written_warning" and prior_3m_written >= 1:
        resulting_level = "serious_warning"
        triggered_rules.append("6.2.6.1 (p.34)：3 个月内出现 2 次书面警告（6.2.5行为），升级为书面严重警告并扣当月 100% 全部绩效。")
        citations.append("6.2.6.1 3个月2次6.2.5升级严重警告（p.34）")

    if resulting_level == "serious_warning" and prior_12m_serious >= 1:
        resulting_level = "dismissal"
        triggered_rules.append("6.2.7.1 (p.35)：12 个月内累计出现 2 次严重警告（6.2.6行为），升级为除名/解除劳动关系（不予补偿）。")
        citations.append("6.2.7.1 累计2次严重警告除名（p.35）")

    # General 12-month escalation when no narrower clause above fired
    if not triggered_rules and within_12m:
        base_rank = _DISCIPLINARY_LEVELS.index(base_level)
        if any(_DISCIPLINARY_LEVELS.index(r["level"]) >= base_rank for r in within_12m):
            next_rank = min(base_rank + 1, len(_DISCIPLINARY_LEVELS) - 1)
            if next_rank > base_rank:
                resulting_level = _DISCIPLINARY_LEVELS[next_rank]
                triggered_rules.append(
                    f"6.2.3 & 6.3.8：首次处分后 12 个月内再有违纪记录，处分由{_DISCIPLINARY_LABELS[base_level]}升级为{_DISCIPLINARY_LABELS[resulting_level]}。"
                )

    if resulting_level == "written_warning":
        perf_deduction_pct = cfg.written_warning_perf_deduction_pct
    elif resulting_level == "serious_warning":
        perf_deduction_pct = cfg.serious_warning_perf_deduction_pct
    else:
        perf_deduction_pct = 0.0

    guardrails: list[dict[str, Any]] = []
    pending_hr_notes = [
        f"F09-5 待人事确认：违纪申诉时限按 {cfg.appeal_deadline_days} 个工作日内提交（6.4.2 p.38 存在“7个工作日内”与“超过7日”差异）。"
    ]
    if is_double_fine_query:
        guardrails.append(
            build_guardrail(
                "double_fine",
                extra_context=f"当前配置 allow_double_fine_clause={cfg.allow_double_fine_clause}，不自动执行加倍现金罚款。",
            )
        )
        citations.extend(["6.2.9 屡教不改条款（p.37）", "1.2 法律法规优先（p.3）", "10.1 政策冲突处理（p.45）"])
        pending_hr_notes.append("F09-6 待人事确认：6.2.9 加倍罚款条款建议由行政人事部确认是否废止或仅作行政合规提示。")

    reset_applied = bool(expired_over_12m) and not triggered_rules
    if expired_over_12m:
        reset_msg = (
            f"存在 {len(expired_over_12m)} 条超过 12 个月的历史处分记录，依 6.2.3/6.3.8 不计入本次累计升级。"
        )
    else:
        reset_msg = ""

    citations.append("6.4.2 违纪申诉期限（p.38）")
    summary = (
        f"本次事件（{_DISCIPLINARY_LABELS[base_level]}）最终核定处分：{_DISCIPLINARY_LABELS[resulting_level]}，"
        f"当月绩效扣减比例 {perf_deduction_pct:g}%。"
    )
    if reset_msg:
        summary = f"{summary} {reset_msg}"

    return {
        "module": "disciplinary",
        "summary": summary,
        "details": {
            "event_date": ev_date.isoformat(),
            "base_level": base_level,
            "resulting_level": resulting_level,
            "resulting_label": _DISCIPLINARY_LABELS[resulting_level],
            "escalated": resulting_level != base_level,
            "perf_deduction_pct": perf_deduction_pct,
            "triggered_rules": triggered_rules,
            "within_12m_count": len(within_12m),
            "expired_over_12m_count": len(expired_over_12m),
            "reset_over_12m_applied": reset_applied,
            "appeal_deadline": f"收到处分通知起 {cfg.appeal_deadline_days} 个工作日内向行政人事部书面申诉（6.4.2 p.38）",
        },
        "cross_chapter_alerts": [],
        "guardrails": guardrails,
        "citations": citations,
        "pending_hr_notes": pending_hr_notes,
    }


def calc_year_end_bonus(
    is_formal_employee: bool = True,
    stayed_until_year_end: bool = True,
    months_since_regularization: float = 12.0,
    annual_sick_leave_days: float = 0.0,
    annual_welfare_leave_days: float = 0.0,
    is_on_standby_training: bool = False,
    has_major_violation: bool = False,
    worked_months_in_year: int = 12,
    config: PolicyConfig | None = None,
) -> dict[str, Any]:
    """Evaluate year-end bonus eligibility and welfare-leave attendance month deductions."""
    if months_since_regularization < 0 or annual_sick_leave_days < 0 or annual_welfare_leave_days < 0:
        raise ValueError("months and leave days cannot be negative")
    if worked_months_in_year < 0 or worked_months_in_year > 12:
        raise ValueError("worked_months_in_year must be between 0 and 12")

    _ = config or PolicyConfig()
    disqualification_reasons: list[str] = []
    if not is_formal_employee:
        disqualification_reasons.append("非正式员工（试用期员工不具备年终奖发放资格，5.3.2 p.29）。")
    if not stayed_until_year_end:
        disqualification_reasons.append("中途离职未做到年终，不具备年终奖发放资格（5.3.2 p.29）。")
    if months_since_regularization < 6.0:
        disqualification_reasons.append(
            f"自然年度内转正仅 {months_since_regularization:g} 个月（须满 6 个自然月，5.3.2 p.29）。"
        )
    if annual_sick_leave_days > 30.0:
        disqualification_reasons.append(
            f"当年累计病假 {annual_sick_leave_days:g} 天（超过 30 天上限，5.3.2 p.29）。"
        )
    if is_on_standby_training:
        disqualification_reasons.append("已列入待岗培训人员，不享受当年年终奖（7.2.3.5 p.41）。")
    if has_major_violation:
        disqualification_reasons.append("存在玩忽职守或严重违法乱纪行为，取消年终奖资格（5.3.2(1) p.29）。")

    eligible = len(disqualification_reasons) == 0

    # Welfare leave attendance month deduction (5.3.2(3)&(4).5 p.29)
    if annual_welfare_leave_days <= 15.0:
        deducted_months = 0
    elif annual_welfare_leave_days < 30.0:
        deducted_months = 1
    elif annual_welfare_leave_days <= 60.0:
        deducted_months = 2
    else:
        deducted_months = 2 + math.ceil((annual_welfare_leave_days - 60.0) / 30.0)

    effective_attendance_months = max(0, worked_months_in_year - deducted_months)
    formula_notice = (
        "制度汇编未包含具体奖金基数与系数公式，该部分规定在《当年度薪酬制度》（尚未入库）；"
        "本系统仅客观核算发放资格、有效出勤月数折减与合规预警，具体发放金额请咨询行政人事部或财务部。"
    )

    citations = ["5.3.2 年终奖发放资格与有效出勤折算（p.29）"]
    if is_on_standby_training:
        citations.append("7.2.3.5 待岗培训年终奖限制（p.41）")

    if eligible:
        summary = (
            f"具备年终奖发放资格；福利假日累计 {annual_welfare_leave_days:g} 天，"
            f"折减缺勤 {deducted_months} 个月，有效出勤月数为 {effective_attendance_months} 个月。"
        )
    else:
        summary = f"不具备年终奖发放资格（{'; '.join(disqualification_reasons)}）。"

    return {
        "module": "year_end_bonus",
        "summary": summary,
        "details": {
            "eligible": eligible,
            "disqualification_reasons": disqualification_reasons,
            "worked_months_in_year": worked_months_in_year,
            "annual_welfare_leave_days": annual_welfare_leave_days,
            "deducted_attendance_months": deducted_months,
            "effective_attendance_months": effective_attendance_months,
            "formula_notice": formula_notice,
        },
        "cross_chapter_alerts": [],
        "guardrails": [],
        "citations": citations,
        "pending_hr_notes": [],
    }


def dify_main(params: dict[str, Any]) -> dict[str, Any]:
    """Unified JSON-in / JSON-out dispatcher ready for Dify Python Sandbox Code Node."""
    if not isinstance(params, dict):
        return {"ok": False, "error": "params must be a dictionary"}

    action = params.get("action")
    if not action:
        return {"ok": False, "error": "Missing required parameter: 'action'"}

    payload = {k: v for k, v in params.items() if k != "action"}
    try:
        if action == "attendance":
            result = calc_attendance(**payload)
        elif action == "leave":
            result = calc_leave_and_annual_leave(**payload)
        elif action == "overtime":
            result = calc_overtime(**payload)
        elif action == "disciplinary":
            result = calc_disciplinary_escalation(**payload)
        elif action == "year_end_bonus":
            result = calc_year_end_bonus(**payload)
        elif action == "guardrail_check":
            query = str(payload.get("query", ""))
            matched = detect_guardrails_from_text(query)
            result = {
                "module": "guardrail_check",
                "summary": f"检测到 {len(matched)} 项劳动法高敏合规护栏。",
                "details": {"query": query, "matched_count": len(matched)},
                "cross_chapter_alerts": [],
                "guardrails": matched,
                "citations": ["1.2 法律法规优先（p.3）", "10.1 政策冲突处理（p.45）"] if matched else [],
                "pending_hr_notes": [],
            }
        else:
            return {"ok": False, "error": f"Unknown action: {action!r}"}
        return {"ok": True, "result": result}
    except (TypeError, ValueError, KeyError) as exc:
        return {"ok": False, "error": str(exc)}
# === End calculator.py ===

def main(action: str, payload_json: str = "{}") -> dict:
    """Dify Code Node entrypoint (all outputs are String for universal Dify UI compatibility)."""
    try:
        payload = json.loads(payload_json) if payload_json and payload_json.strip() else {}
        if not isinstance(payload, dict):
            return {
                "ok": "false",
                "summary": "",
                "result_json": "{}",
                "has_guardrail": "false",
                "guardrail_json": "[]",
                "error": "payload_json must decode to a JSON object",
            }
    except Exception as exc:
        return {
            "ok": "false",
            "summary": "",
            "result_json": "{}",
            "has_guardrail": "false",
            "guardrail_json": "[]",
            "error": f"Invalid payload_json: {exc}",
        }

    params = {"action": action, **payload}
    out = dify_main(params)
    if not out.get("ok"):
        return {
            "ok": "false",
            "summary": "",
            "result_json": "{}",
            "has_guardrail": "false",
            "guardrail_json": "[]",
            "error": str(out.get("error", "Unknown error")),
        }
    res = out["result"]
    guardrails = res.get("guardrails", [])
    return {
        "ok": "true",
        "summary": str(res.get("summary", "")),
        "result_json": json.dumps(res, ensure_ascii=False),
        "has_guardrail": "true" if guardrails else "false",
        "guardrail_json": json.dumps(guardrails, ensure_ascii=False),
        "error": "",
    }
