"""Policy configuration constants and pending HR confirmation parameters (F09)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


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
