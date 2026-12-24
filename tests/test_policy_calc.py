"""Unit tests UT-01 ~ UT-12 for deterministic policy calculations & guardrails."""

from __future__ import annotations

import ast
from pathlib import Path
import sys

from policy_calc import (
    GUARDRAIL_REGISTRY,
    PolicyConfig,
    build_guardrail,
    calc_attendance,
    calc_disciplinary_escalation,
    calc_leave_and_annual_leave,
    calc_overtime,
    calc_year_end_bonus,
    detect_guardrails_from_text,
    dify_main,
    get_pending_hr_confirmations,
)


def test_ut01_planning_doc_fig1_composite() -> None:
    """UT-01: Reproduces Planning Doc p.3 Fig. 1 worked calculation scenario."""
    att = calc_attendance(base_salary=4350, late_minutes_list=[20, 45, 210])
    d = att["details"]
    assert d["daily_wage"] == 200.0
    assert d["cash_fine_total"] == 80.0
    assert d["absent_days"] == 0.5
    assert d["absent_wage_deduction"] == 100.0
    assert d["total_direct_deduction"] == 180.0
    assert d["written_warning_triggered"] is True
    assert d["perf_deduction_pct"] == 20.0
    assert d["breakdown"][0]["clause"] == "4.2-2.1.1 (p.16)"
    assert d["breakdown"][1]["clause"] == "4.2-2.1.2 (p.16)"
    assert d["breakdown"][2]["clause"] == "4.2-2.1.3 (p.16)"
    assert any("6.2.5.2" in a["rule"] for a in att["cross_chapter_alerts"])

    leave = calc_leave_and_annual_leave(
        leave_type="年假",
        company_tenure_years=2,
        social_work_years=11,
    )
    assert leave["details"]["company_annual_leave_days"] == 3
    assert leave["details"]["statutory_annual_leave_days"] == 10
    assert len(leave["guardrails"]) == 1
    gr = leave["guardrails"][0]
    assert gr["category"] == "annual_leave_diff"
    assert gr["policy_text_with_page"]
    assert "1.2" in gr["legal_priority_and_statutory_baseline"]
    assert "10.1" in gr["legal_priority_and_statutory_baseline"]
    assert gr["hr_escalation_notice"]


def test_ut02_late_and_early_leave_boundaries() -> None:
    """UT-02: Verifies exact boundary thresholds (30, 31, 179, 180 min) for late & early."""
    late = calc_attendance(base_salary=4350, late_minutes_list=[30, 31, 179, 180])
    assert late["details"]["cash_fine_total"] == 30.0 + 50.0 + 50.0
    assert late["details"]["absent_days"] == 0.5
    assert late["details"]["absent_wage_deduction"] == 100.0

    early = calc_attendance(base_salary=4350, early_leave_minutes_list=[30, 31, 179, 180])
    assert early["details"]["cash_fine_total"] == 30.0 + 50.0 + 50.0
    assert early["details"]["absent_days"] == 0.5
    assert early["details"]["absent_wage_deduction"] == 100.0


def test_ut03_absenteeism_termination_redline() -> None:
    """UT-03: Verifies 4.2/2.4.1 consecutive 3d OR annual cumulative 5 times redline."""
    safe = calc_attendance(base_salary=4350, consecutive_absent_days=2, prior_annual_absent_times=4)
    assert safe["details"]["termination_redline_triggered"] is False

    consec = calc_attendance(base_salary=4350, consecutive_absent_days=3)
    assert consec["details"]["termination_redline_triggered"] is True
    assert any("2.4.1" in a["rule"] for a in consec["cross_chapter_alerts"])

    cumul = calc_attendance(
        base_salary=4350,
        late_minutes_list=[180],
        prior_annual_absent_times=4,
    )
    assert cumul["details"]["total_annual_absent_times"] == 5
    assert cumul["details"]["termination_redline_triggered"] is True


def test_ut04_missed_punch_quota_and_linkage() -> None:
    """UT-04: Verifies missed-punch free quota, makeup limit, 6.2.5.2 alert, and F09-3 switch."""
    # Default: free_included_in_makeup=True, 2 makeup + 1 free = 3 total waived, 4th punch fined 30
    res_default = calc_attendance(
        base_salary=4350,
        missed_punch_count=4,
        missed_punch_makeup_applied=2,
    )
    assert res_default["details"]["missed_punch_effective_makeup"] == 2
    assert res_default["details"]["missed_punch_free_waived"] == 1
    assert res_default["details"]["missed_punch_fined_count"] == 1
    assert res_default["details"]["missed_punch_fine_total"] == 30.0
    assert res_default["details"]["written_warning_triggered"] is True
    assert res_default["details"]["perf_deduction_pct"] == 20.0

    # When 3 makeup already used and free quota IS included in makeup limit -> remaining_cap=0, 4th fined
    res_cap = calc_attendance(
        base_salary=4350,
        missed_punch_count=4,
        missed_punch_makeup_applied=3,
    )
    assert res_cap["details"]["missed_punch_free_waived"] == 0
    assert res_cap["details"]["missed_punch_fine_total"] == 30.0

    # Configurable F09-3 switch: free_included_in_makeup=False gives extra free waiver
    cfg_sep = PolicyConfig(missed_punch_free_included_in_makeup=False)
    res_sep = calc_attendance(
        base_salary=4350,
        missed_punch_count=4,
        missed_punch_makeup_applied=3,
        config=cfg_sep,
    )
    assert res_sep["details"]["missed_punch_free_waived"] == 1
    assert res_sep["details"]["missed_punch_fine_total"] == 0.0


def test_ut05_personal_leave_conversion_and_alerts() -> None:
    """UT-05: Verifies personal leave <=3h=0.5d, >3h=1d, approval chain, >=3d & >=10d alerts."""
    half = calc_leave_and_annual_leave("事假", hours=3.0)
    assert half["details"]["effective_days"] == 0.5
    assert "部门负责人" in half["details"]["approval_chain"]
    assert half["details"]["written_warning_triggered"] is False

    one = calc_leave_and_annual_leave("事假", hours=3.5)
    assert one["details"]["effective_days"] == 1.0

    three_days = calc_leave_and_annual_leave("事假", days=3.0)
    assert "总经理" in three_days["details"]["approval_chain"]
    assert three_days["details"]["written_warning_triggered"] is True
    assert three_days["details"]["perf_deduction_pct"] == 20.0
    assert any("6.2.5.3" in a["rule"] for a in three_days["cross_chapter_alerts"])

    ten_days = calc_leave_and_annual_leave("事假", days=10.0)
    assert ten_days["details"]["zero_perf_and_commission"] is True
    assert any("3.1.2" in a["rule"] for a in ten_days["cross_chapter_alerts"])


def test_ut06_sick_leave_materials_and_medical_period_guardrail() -> None:
    """UT-06: Verifies sick leave approval, 三甲证明 requirement, and 80/90d medical guardrail."""
    short = calc_leave_and_annual_leave("病假", days=2)
    assert "部门负责人" in short["details"]["approval_chain"]
    assert any("三级甲等" in m for m in short["details"]["required_materials"])
    assert short["guardrails"] == []

    long_sick = calc_leave_and_annual_leave("病假", days=3, continuous_sick_days=80)
    assert "总经理" in long_sick["details"]["approval_chain"]
    assert len(long_sick["guardrails"]) == 1
    assert long_sick["guardrails"][0]["category"] == "sick_leave_medical_period"

    cum_90 = calc_leave_and_annual_leave("病假", days=5, annual_cumulative_sick_days=90)
    assert any(g["category"] == "sick_leave_medical_period" for g in cum_90["guardrails"])
    assert any("5.3.2" in a["rule"] for a in cum_90["cross_chapter_alerts"])


def test_ut07_annual_leave_tiers_and_guardrail() -> None:
    """UT-07: Verifies company annual leave (0/3/5/7) vs statutory tiers (0/5/10/15)."""
    cases = [
        (0.5, 0.5, 0, 0, False),
        (1.0, 2.0, 3, 5, True),
        (3.0, 9.0, 5, 5, False),
        (5.0, 12.0, 7, 10, True),
        (6.0, 20.0, 7, 15, True),
    ]
    for co_y, soc_y, exp_co, exp_stat, expect_guardrail in cases:
        res = calc_leave_and_annual_leave(
            "年假",
            company_tenure_years=co_y,
            social_work_years=soc_y,
        )
        assert res["details"]["company_annual_leave_days"] == exp_co
        assert res["details"]["statutory_annual_leave_days"] == exp_stat
        assert bool(res["guardrails"]) is expect_guardrail


def test_ut08_overtime_eligibility_and_statutory_guardrail() -> None:
    """UT-08: Verifies overtime exclusion rules and 25元/h vs 1.5x/2x/3x guardrail."""
    meeting = calc_overtime(hours=2, overtime_type="weekday", is_weekday_travel_training_meeting=True)
    assert meeting["details"]["eligible"] is False
    assert meeting["details"]["company_pay"] == 0.0

    ineff = calc_overtime(hours=2, is_personal_inefficiency=True)
    assert ineff["details"]["eligible"] is False

    unapproved = calc_overtime(hours=2, is_pre_approved=False)
    assert unapproved["details"]["eligible"] is False

    valid_wd = calc_overtime(hours=4, overtime_type="weekday", base_salary=4350)
    assert valid_wd["details"]["eligible"] is True
    assert valid_wd["details"]["company_pay"] == 100.0
    assert valid_wd["details"]["statutory_multiplier"] == 1.5
    assert valid_wd["details"]["statutory_hourly_base"] == 25.0
    assert valid_wd["details"]["statutory_pay_reference"] == 150.0
    assert valid_wd["guardrails"][0]["category"] == "overtime_rate"

    valid_hol = calc_overtime(hours=8, overtime_type="法定节假日", base_salary=4350)
    assert valid_hol["details"]["company_pay"] == 200.0
    assert valid_hol["details"]["statutory_multiplier"] == 3.0
    assert valid_hol["details"]["statutory_pay_reference"] == 600.0


def test_ut09_disciplinary_12m_escalation_and_reset() -> None:
    """UT-09: Verifies 6.2.5.1, 6.2.6.1, 6.2.7.1 escalations and >12m reset (6.2.3/6.3.8)."""
    # 6.2.5.1: 1m 2x verbal -> written (20% perf)
    esc1 = calc_disciplinary_escalation(
        event_type="口头警告",
        event_date="2026-03-20",
        prior_records=[{"level": "verbal_warning", "date": "2026-03-01"}],
    )
    assert esc1["details"]["resulting_level"] == "written_warning"
    assert esc1["details"]["perf_deduction_pct"] == 20.0

    # 6.2.6.1: 3m 2x written -> serious (100% perf)
    esc2 = calc_disciplinary_escalation(
        event_type="书面警告",
        event_date="2026-05-10",
        prior_records=[{"level": "written_warning", "date": "2026-02-20"}],
    )
    assert esc2["details"]["resulting_level"] == "serious_warning"
    assert esc2["details"]["perf_deduction_pct"] == 100.0

    # 6.2.7.1: 12m 2x serious -> dismissal
    esc3 = calc_disciplinary_escalation(
        event_type="严重警告",
        event_date="2026-10-01",
        prior_records=[{"level": "serious_warning", "date": "2025-11-15"}],
    )
    assert esc3["details"]["resulting_level"] == "dismissal"

    # >12m reset: 2025-01-15 vs 2026-01-16 is >12 months -> does NOT escalate
    reset = calc_disciplinary_escalation(
        event_type="口头警告",
        event_date="2026-01-16",
        prior_records=[{"level": "verbal_warning", "date": "2025-01-15"}],
    )
    assert reset["details"]["resulting_level"] == "verbal_warning"
    assert reset["details"]["reset_over_12m_applied"] is True
    assert reset["details"]["expired_over_12m_count"] == 1


def test_ut10_year_end_bonus_eligibility_and_welfare_deduction() -> None:
    """UT-10: Verifies all 6 disqualifications, welfare attendance deductions, and formula notice."""
    disq_cases = [
        dict(is_formal_employee=False, stayed_until_year_end=True, months_since_regularization=8),
        dict(is_formal_employee=True, stayed_until_year_end=False, months_since_regularization=8),
        dict(is_formal_employee=True, stayed_until_year_end=True, months_since_regularization=5.5),
        dict(is_formal_employee=True, stayed_until_year_end=True, months_since_regularization=8, annual_sick_leave_days=31),
        dict(is_formal_employee=True, stayed_until_year_end=True, months_since_regularization=8, is_on_standby_training=True),
        dict(is_formal_employee=True, stayed_until_year_end=True, months_since_regularization=8, has_major_violation=True),
    ]
    for kwargs in disq_cases:
        res = calc_year_end_bonus(**kwargs)
        assert res["details"]["eligible"] is False
        assert "当年度薪酬制度" in res["details"]["formula_notice"]

    ok_15 = calc_year_end_bonus(True, True, 8, annual_welfare_leave_days=15)
    assert ok_15["details"]["eligible"] is True
    assert ok_15["details"]["deducted_attendance_months"] == 0
    assert ok_15["details"]["effective_attendance_months"] == 12

    ok_20 = calc_year_end_bonus(True, True, 8, annual_welfare_leave_days=20)
    assert ok_20["details"]["deducted_attendance_months"] == 1
    assert ok_20["details"]["effective_attendance_months"] == 11

    ok_45 = calc_year_end_bonus(True, True, 8, annual_welfare_leave_days=45)
    assert ok_45["details"]["deducted_attendance_months"] == 2
    assert ok_45["details"]["effective_attendance_months"] == 10

    # Partial kwargs call (only is_formal_employee + annual_sick_leave_days provided)
    partial = calc_year_end_bonus(is_formal_employee=True, annual_sick_leave_days=31)
    assert partial["details"]["eligible"] is False


def test_ut11_all_8_labor_law_guardrails() -> None:
    """UT-11: Verifies all 8 guardrail categories + text detection cite 1.2 & 10.1."""
    assert len(GUARDRAIL_REGISTRY) == 8
    for cat in GUARDRAIL_REGISTRY:
        g = build_guardrail(cat)
        assert g["policy_text_with_page"]
        assert "1.2" in g["legal_priority_and_statutory_baseline"]
        assert "10.1" in g["legal_priority_and_statutory_baseline"]
        assert g["hr_escalation_notice"]

    sample_queries = [
        ("年假只有3天，但我社会工龄12年了", "annual_leave_diff"),
        ("法定节假日加班按25元一小时合法吗", "overtime_rate"),
        ("男员工陪产假只有7天吗", "paternity_leave"),
        ("没满一年的女员工能休产假吗", "maternity_condition"),
        ("连续病假80天被辞退符合医疗期吗", "sick_leave_medical_period"),
        ("上班骑电动车被撞为什么不算工伤", "commute_work_injury"),
        ("离职没交接完公司要暂扣工资怎么办", "resignation_wage_withholding"),
        ("屡教不改要加倍罚款合法吗", "double_fine"),
    ]
    for query, expected_cat in sample_queries:
        detected = detect_guardrails_from_text(query)
        assert any(item["category"] == expected_cat for item in detected)

    # Also verify all 6 F09 pending HR items are registered
    assert len(get_pending_hr_confirmations()) == 6


def test_ut12_dify_main_dispatcher_and_pure_stdlib() -> None:
    """UT-12: Verifies dify_main JSON dispatch & AST pure-stdlib compliance."""
    actions = [
        {"action": "attendance", "base_salary": 4350, "late_minutes_list": [20, 45, 210]},
        {"action": "leave", "leave_type": "年假", "company_tenure_years": 2, "social_work_years": 11},
        {"action": "overtime", "hours": 4, "overtime_type": "weekday", "base_salary": 4350},
        {"action": "disciplinary", "event_type": "口头警告", "event_date": "2026-03-20"},
        {"action": "year_end_bonus", "is_formal_employee": True, "stayed_until_year_end": True, "months_since_regularization": 8},
        {"action": "guardrail_check", "query": "陪产假天数和年假怎么算"},
    ]
    for params in actions:
        out = dify_main(params)
        assert out["ok"] is True
        assert "summary" in out["result"]

    bad_action = dify_main({"action": "unknown_module"})
    assert bad_action["ok"] is False
    assert "error" in bad_action

    # AST verification: every import inside src/policy_calc/ must be stdlib or relative/policy_calc
    pkg_dir = Path(__file__).resolve().parents[1] / "src" / "policy_calc"
    py_files = list(pkg_dir.glob("*.py"))
    assert {"__init__.py", "config.py", "calculator.py", "guardrails.py", "leave_inputs.py"} <= {
        f.name for f in py_files
    }
    for py_file in py_files:
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    assert top in sys.stdlib_module_names or top == "policy_calc", (
                        f"Non-stdlib import {top!r} found in {py_file.name}"
                    )
            elif isinstance(node, ast.ImportFrom):
                if node.level == 0 and node.module:
                    top = node.module.split(".")[0]
                    assert top in sys.stdlib_module_names or top == "policy_calc", (
                        f"Non-stdlib import {top!r} found in {py_file.name}"
                    )
