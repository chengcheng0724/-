"""Two-tier Dify SSE Proxy & deterministic local fallback engine (F05 / F10~F13 / F14)."""

from __future__ import annotations

import json
import re
import time
from typing import Any, AsyncIterator, Iterable
import uuid

import httpx

from policy_calc import (
    PolicyConfig,
    calc_attendance,
    calc_year_end_bonus,
    build_guardrail,
    calc_leave_and_annual_leave,
    calc_overtime,
    detect_guardrails_from_text,
)

from .handbook_answers import handbook_parts
from .routing import local_intent, question_parts
from .conversations import remote_text
from .rule_inputs import attendance_facts, normalized, warning_scenarios
from policy_calc.leave_inputs import personal_leave
from .auth import AuthUser, get_authorized_topics
from .config import GatewaySettings, OA_CARDS_CATALOG, TOPICS
from .retriever_local import LocalPolicyRetriever


_EXTERNAL_UNINDEXED_POLICIES: tuple[tuple[str, str, str], ...] = (
    ("绩效考核细则", "《员工绩效考核管理制度 / 岗位绩效基数表》", "行政人事部 / 所在部门负责人"),
    ("绩效工资基数", "《当年度薪酬制度 / 员工绩效基数核定表》", "行政人事部"),
    ("年终奖公式", "《当年度薪酬制度》（含岗位系数、工龄系数与发放公式）", "行政人事部或财务部"),
    ("计算公式", "《当年度薪酬制度》（尚未收录至当前知识库）", "行政人事部或财务部"),
    ("薪酬制度", "《当年度薪酬制度》", "行政人事部"),
    ("出差报销标准", "《财务管理制度 / 差旅费报销细则》", "财务部"),
    ("差旅报销", "《财务管理制度 / 差旅费报销细则》", "财务部"),
    ("报销标准", "《财务管理制度》", "财务部"),
    ("保密协议", "《员工保密及竞业限制协议（个人签署原件）》", "行政人事部"),
)


def format_sse(event: str, data: dict[str, Any]) -> str:
    """Format a single Server-Sent Events frame."""
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def select_oa_cards(query: str, answer_text: str) -> list[dict[str, Any]]:
    """Select contextual DingTalk OA approval shortcut cards relevant to the interaction."""
    if re.search("暂未收录|请补充|未在《|资料尚未|无法核验", answer_text):
        return []
    if ("以下为相关原文" in answer_text or "请确认时长" in answer_text
            or ("年终奖" in query and not re.search("申请|办理|申诉", query))):
        return []
    combined = query
    selected: list[dict[str, Any]] = []
    for card in OA_CARDS_CATALOG:
        if card["card_id"] == "oa_special_attendance" and not re.search(r"补登|补卡|漏卡|漏打卡|打卡|说明|申诉", query):
            continue
        if any(kw in combined for kw in card["keywords"]):
            selected.append(
                {
                    "card_id": card["card_id"],
                    "title": card["title"],
                    "tag": card["tag"],
                    "approval_chain": card["approval_chain"],
                    "notice": card["notice"],
                    "deeplink": "",
                }
            )
    return selected[:3]


def _render_guardrail_markdown(g: dict[str, Any]) -> list[str]:
    """Render 3-part labor-law compliance guardrail faithfully."""
    return [
        f"#### {g['title'].removesuffix('合规护栏')}与办理提醒",
        f"1. **公司现行制度原文及页码**：{g['policy_text_with_page']}",
        f"2. **法律法规优先总原则与法定基准**：{g['legal_priority_and_statutory_baseline']}",
        f"3. **沟通与确认边界**：{g['hr_escalation_notice']}",
    ]


def _extract_tenure_inputs(query: str) -> tuple[float | None, float | None]:
    comp_m = re.search(r"(?:入职(?:公司)?|本司工龄|司龄|在本司工作|连续服务|公司工龄|在公司(?:干|工作|上班))\s*(?:满|了|已经|是|有)?\s*(\d{1,2}(?:\.\d+)?)\s*年", query)
    soc_m = re.search(r"(?:社会工龄|累计工龄|社会累计工龄|工作年限|社会累计工作|累计工作|总工龄)\s*(?:满|了|已经|是|有)?\s*(\d{1,2}(?:\.\d+)?)\s*年", query)
    comp_years = float(comp_m.group(1)) if comp_m else None
    soc_years = float(soc_m.group(1)) if soc_m else None
    return comp_years, soc_years


def build_local_fallback_answer(
    query: str,
    topic_id: str,
    retriever: LocalPolicyRetriever,
) -> tuple[str, list[dict[str, Any]], list[dict[str, Any]]]:
    parts = question_parts(query, retriever) if topic_id == "general_policy" else [query]
    if len(parts) == 1:
        return _answer_one(query, topic_id, retriever)
    answers, refs, cards = [], {}, {}
    for i, part in enumerate(parts, 1):
        body, sources, actions = _answer_one(part, topic_id, retriever)
        answers.append(body.replace("### 结论速览", f"### 问题 {i}", 1))
        refs.update({c["clause_id"]: c for c in sources})
        cards.update({c["card_id"]: c for c in actions})
    return "\n\n".join(answers), list(refs.values()), list(cards.values())


def _answer_one(query: str, topic_id: str, retriever: LocalPolicyRetriever):
    """Answer from the local handbook, deterministic rules and review notices."""
    q = normalized(query.strip())
    if topic_id == "aftersales_tech":
        return (
            "### 售后维保与工程运维专属知识层\n\n当前无法核验设备手册。请记录设备型号、报警码和现场现象，联系售后维保部或技术研发部。"
            "你可以先起草现场摘要，待核实后补充处理记录。", [], []
        )
    for text, refs in handbook_parts(q, retriever, boundary=True):
        return "### 结论速览\n- " + text, retriever.lookup_clauses(refs, query_hint=q), []

    sections: list[str] = []
    summary_bullets: list[str] = []
    cited_ids: list[str] = []

    # 1. Unindexed external boundary check
    for kw, doc_name, dept in _EXTERNAL_UNINDEXED_POLICIES:
        if kw in q and not any(tok in q for tok in ("年终奖", "病假", "迟到", "早退", "加班", "年假")):
            text = (
                f"### 制度检索边界说明\n\n"
                f"您咨询的 **“{kw}”** 属于外部专项文件 {doc_name} 的管理范畴，当前企业知识库暂未收录该文件，因此**无法提供具体公式、系数或报销金额细则，亦不作任何猜测**。\n\n"
                f"- **建议对接部门**：请向 **{dept}** 核实最新正式执行口径。\n"
            )
            cits = []
            return text, cits, select_oa_cards(q, text)

    # 2. Composite / attendance calculation
    facts = attendance_facts(q)
    late_minutes, early_minutes, base_salary = facts.late, facts.early, facts.salary
    missed_count = facts.missed
    if facts.issue:
        return "### 结论速览\n- " + facts.issue, [], []
    has_attendance = bool(late_minutes or early_minutes or facts.absence or missed_count > 0 or (("迟到" in q or "早退" in q) and "扣" in q))

    comp_years, soc_years = _extract_tenure_inputs(q)
    has_annual_leave = "年假" in q or "年休假" in q

    # 3. Overtime
    has_overtime = "加班" in q

    # 4. Year-end bonus
    has_bonus = "年终奖" in q

    if has_annual_leave and (comp_years is None or soc_years is None or soc_years < comp_years):
        if comp_years is not None and soc_years is not None:
            prompt = "社会累计工龄不能小于本司工龄，请核对后重新填写。"
        elif any(k in q for k in ("申请", "提前", "流程", "跨年", "申报")):
            prompt = "请提前 **7 天** 向部门负责人申报，经批准后休假。公司制度规定年假不可跨年度累计。"
        else:
            missing = [key for key, value in (("本司工龄", comp_years), ("社会累计工龄", soc_years)) if value is None]
            prompt = "要计算个人年假，请补充 **" + "、".join(missing) + "**（年）。社会累计工龄包含在本公司的工作时间。"
        summary_bullets.append(prompt)
        sections.append("\n".join(_render_guardrail_markdown(build_guardrail("annual_leave_diff"))))
        cited_ids.extend(["5.2.3.4-B", "1.2", "10.1"])
    elif has_annual_leave:
        cy, sy = comp_years, soc_years
        res = calc_leave_and_annual_leave(
            leave_type="年假",
            company_tenure_years=cy,
            social_work_years=sy,
        )
        d = res["details"]
        summary_bullets.append(
            f"**年假天数**：公司制度口径为 **{d['company_annual_leave_days']} 天**（本司工龄 {cy:g} 年）；"
            f"法定基准口径为 **{d['statutory_annual_leave_days']} 天**（社会累计工龄 {sy:g} 年）。"
        )
        block = [
            "### 年假核定（含口径差异合规提示）",
            f"- 依据《管理制度汇编》`5.2.3.4-B`（p.28），您在本司连续服务 **{cy:g} 年**对应公司年假 **{d['company_annual_leave_days']} 天**（须提前 7 天申报，原则上不可跨年）。",
            f"- 依据《职工带薪年休假条例》，社会累计工龄 **{sy:g} 年**对应法定年假 **{d['statutory_annual_leave_days']} 天**。",
        ]
        for g in res["guardrails"]:
            block.append("")
            block.extend(_render_guardrail_markdown(g))
        sections.append("\n".join(block))
        cited_ids.extend(["5.2.3.4-B", "1.2", "10.1"])

    threshold = PolicyConfig().late_tier2_max_minutes_exclusive
    needs_salary = bool(facts.absence) or any(minutes >= threshold for minutes in late_minutes + early_minutes)
    missing = []
    if "迟到" in q and not late_minutes:
        missing.append("每次迟到的分钟数")
    if "早退" in q and not early_minutes:
        missing.append("每次早退的分钟数")
    if missed_count and facts.makeup is None:
        missing.append("已补登次数（未补登请填 0）")
    if needs_salary and not base_salary:
        fixed = [m for m in late_minutes + early_minutes if m < threshold]
        if fixed:
            cfg = PolicyConfig()
            entries = [f"{m:g} 分钟按 {cfg.late_tier1_fine if m <= cfg.late_tier1_max_minutes else cfg.late_tier2_fine:g} 元" for m in fixed]
            summary_bullets.append("、".join(entries) + "。")
        if facts.absence:
            summary_bullets.append(f"暂按旷工 {facts.absence:g} 天试算，折薪口径请向行政人事部核实。")
            cited_ids.append("5.1.1")
        else:
            summary_bullets.append("单次满 3 小时折算旷工半天，折薪金额待试算。")
        if len(late_minutes) >= 3:
            summary_bullets.append("若为同月的实际记录，还涉及书面警告，请向行政人事部核实。")
            cited_ids.append("6.2.5.2")
        missing.append("月基本工资（元）")
    if has_attendance and missing:
        summary_bullets.append("计算考勤扣款还需要以下信息，请补充 **" + "、".join(missing) + "**。")
        sections.append("### 考勤试算\n请按本月实际记录填写。结果仅供核对，最终由行政人事部确认。")
        if "迟到" in q:
            cited_ids.extend(["4.2-2.1.1", "4.2-2.1.2", "4.2-2.1.3"])
        if "早退" in q:
            cited_ids.extend(["4.2-2.2.1", "4.2-2.2.2", "4.2-2.2.3"])
        if missed_count:
            cited_ids.extend(["4.2-2.5.1", "4.2-2.5.3"])
    elif has_attendance:
        att = calc_attendance(
            base_salary=base_salary if needs_salary else None,
            late_minutes_list=late_minutes,
            early_leave_minutes_list=early_minutes,
            unauthorized_absent_days=facts.absence,
            missed_punch_count=missed_count,
            missed_punch_makeup_applied=facts.makeup or 0,
        )
        ad = att["details"]
        summary = f"按现有规则试算，**直接扣款合计 {ad['total_direct_deduction']:.2f} 元**"
        if ad["absent_days"]:
            summary += f"（现金罚款 {ad['cash_fine_total']:.2f} 元，旷工折薪 {ad['absent_wage_deduction']:.2f} 元）"
        if ad["written_warning_triggered"]:
            summary += f"；另涉及 **书面警告一次** 及当月 **{ad['perf_deduction_pct']:g}% 绩效工资**"
            cited_ids.append("6.2.5.2")
        summary_bullets.append(summary + "。")
        rows = []
        if facts.absence:
            rows.append(f"| 旷工 | 按日工资试算 | — | {facts.absence:g} 天 |")
        for row in ad["breakdown"]:
            clause_label = row["clause"]
            label = "满 3 小时，折算旷工半天" if row["absent_days"] else row["rule"]
            rule_desc = f"`{clause_label}`　{label}"
            rows.append(
                f"| {row['type']} {row['minutes']:g} 分钟 | {rule_desc} | {row['cash_fine']:.2f} 元 | {row['absent_days']:g} 天 |"
            )
            cited_ids.append(clause_label.split()[0])
        if missed_count:
            cited_ids.extend(["4.2-2.5.1", "4.2-2.5.3"])
            rows.append(f"| 漏卡 {missed_count} 次 | 已补登 {facts.makeup} 次，有效 {ad['missed_punch_effective_makeup']} 次，"
                        f"免罚 {ad['missed_punch_free_waived']} 次，计费 {ad['missed_punch_fined_count']} 次 | {ad['missed_punch_fine_total']:.2f} 元 | — |")
            summary_bullets.append("暂按发生次数统计漏卡。免罚与补登上限、处分口径待行政人事部确认。")
        table_md = (
            "| 违纪情形 | 适用条款 | 现金罚款 | 折算旷工 |\n"
            "| --- | --- | ---: | ---: |\n" + "\n".join(rows)
        )
        block = ["### 本月考勤明细", "", table_md, ""]
        if ad["absent_days"]:
            block.append(
                f"- **日工资试算**：`{ad['base_salary']:g} ÷ {ad['workdays_in_month']} = {ad['daily_wage']:.2f} 元/天`。"
                f"本次暂按 {ad['workdays_in_month']} 天估算，实际以当月应出勤天数或约定金额为准（`5.1.1`，p.24）。"
            )
            cited_ids.append("5.1.1")
        if ad["written_warning_triggered"]:
            block.append("- 处分及绩效调整需单独核实，不计入上表直接扣款。")
        sections.append("\n".join(block))

    if has_overtime:
        hrs_m = re.search(r"加班(?:了|共|时长|时间|为|约|\s)*(\d{1,4}(?:\.\d+)?)\s*小时", q)
        days = {"法定节假日": "statutory_holiday", "法定假日": "statutory_holiday",
                "周末": "rest_day", "休息日": "rest_day", "周六": "rest_day",
                "周日": "rest_day", "工作日": "weekday", "平日": "weekday"}
        ot_type = next((value for word, value in days.items() if word in q), None)
        guards = [build_guardrail("overtime_rate")]
        meeting = re.search(r"(?:工作日|周[一二三四五]).{0,6}(?:开会|出差|培训)", q)
        if meeting:
            summary_bullets.append("按手册，正常工作日出差、培训、开会超出 7.5 小时的部分不计入加班。")
            cited_ids.append("4.2-3.3.3")
        if re.search(r"(未|没有|没|未经)(事先|提前)?(申请|申报|审批|获批|批准|报备)", q):
            summary_bullets.append("未提前获批的加班，请先向部门负责人和行政人事部确认认定情况。")
        elif meeting and ot_type in (None, "weekday"):
            pass
        elif not hrs_m or float(hrs_m[1]) <= 0 or not ot_type:
            summary_bullets.append("加班需提前报备并获批。公司制度允许申请补休，请与部门负责人确认安排。")
            if hrs_m or any(k in q for k in ("算", "多少", "钱", "费", "工资")):
                missing = []
                if not hrs_m or float(hrs_m[1]) <= 0:
                    missing.append("加班时长（小时）")
                if not ot_type:
                    missing.append("日期类型（工作日、休息日或法定节假日）")
                summary_bullets.append("如需试算，请补充 **" + "、".join(missing) + "**。")
        else:
            hrs = float(hrs_m[1])
            ot = calc_overtime(hours=hrs, overtime_type=ot_type, base_salary=base_salary or None)
            guards = ot["guardrails"]
            summary_bullets.append(
                f"若已提前获批，按公司标准试算，{hrs:g} 小时加班费为 **{ot['details']['company_pay']:.2f} 元**。"
            )
        block = ["### 加班审批与补休", "请在钉钉提交加班申请，经部门主管签字和人资审核后，可申请调休或按制度核算。"]
        for g in guards:
            block.extend(_render_guardrail_markdown(g))
        sections.append("\n".join(block))
        cited_ids.extend(["4.2-3.3.2", "5.1.3.1", "1.2", "10.1"])

    if has_bonus:
        sick_m = re.search(r"病假[^0-9]*(\d+(?:\.\d+)?)\s*天", q)
        sick_days = float(sick_m[1]) if sick_m else None
        welfare = re.search(r"(\d{1,3}(?:\.\d+)?)\s*天福利假|福利假\s*(\d{1,3}(?:\.\d+)?)\s*天", q)
        if welfare:
            bonus = calc_year_end_bonus(annual_welfare_leave_days=float(welfare[1] or welfare[2]))["details"]
            summary_bullets.append(f"若其他条件符合、按全年 12 个月试算，福利假折为缺勤 {bonus['deducted_attendance_months']} 个月，"
                                   f"有效出勤 {bonus['effective_attendance_months']} 个月。")
        if "待岗" in q:
            summary_bullets.append("被列入待岗培训的人员不享受当年年终奖。")
            cited_ids.append("7.2.3.5")
        summary_bullets.append(
            "关于 **年终奖计算公式**：因《当年度薪酬制度》暂未收录至当前知识库，无法提供具体公式与系数；"
            "通用原则见 `5.3.2`（p.29），其中累计病假超过 30 天将不享受当年度年终奖。"
        )
        block = [
            "### 年终奖制度边界与病假资格联动",
            f"- **未入库边界声明**：年终奖的具体岗位系数、工龄系数及计算公式规定在《当年度薪酬制度》中，该文件尚未录入当前知识库，请向 **行政人事部或财务部** 核实。",
            "- 请同时核对转正时间、在职情况和全年出勤记录，不能仅凭病假天数确定个人资格。",
        ]
        if sick_days is not None and sick_days >= 80.0:
            for g in detect_guardrails_from_text("病假 80天 医疗期"):
                block.append("")
                block.extend(_render_guardrail_markdown(g))
        sections.append("\n".join(block))
        cited_ids.extend(["5.3.2", "4.2-3.2.6"])

    if not has_attendance and any(word in q for word in ("漏卡", "补卡", "忘记打卡", "忘打卡", "未打卡", "忘了打卡")):
        summary_bullets.append("请填写 **特殊考勤说明**，提交部门负责人审核。办公室人员当月漏卡补登上限为 **3 次**。")
        sections.append("### 补登材料\n请写明漏卡日期、实际到离岗时间和原因，附上可以核对的出勤记录。")
        cited_ids.extend(["4.2-2.5.2", "4.2-2.5.3", "4.2-2.5.1"])

    guards = detect_guardrails_from_text(q)
    guard_types = {g["category"] for g in guards}
    for text, refs in handbook_parts(q, retriever):
        summary_bullets.append(text)
        cited_ids.extend(refs)
    if "commute_work_injury" in guard_types:
        summary_bullets.insert(0, "通勤事故涉及责任认定，请保留事故责任认定材料并联系行政人事部，勿仅按普通病假判断。")
        cited_ids.extend(["5.2.3.4-A", "4.2-3.2.7"])
    elif "resignation_wage_withholding" in guard_types:
        summary_bullets.insert(0, "手册提及未完成离职手续时的工资处理，具体结算请及时与行政人事部核对，注意下方适用边界。")
        cited_ids.extend(["3.4.4", "3.4.5.2"])
    elif "sick_leave_medical_period" in guard_types and any(k in q for k in ("解除", "辞退", "开除")):
        summary_bullets.append("涉及医疗期和劳动关系，不能仅按病假天数判断，请由行政人事部核实。")
        cited_ids.append("4.2-3.2.6")
    elif not sections:
        matched_leave = None
        for kw in ("陪产假", "护理假", "产假", "婚假", "丧假", "事假", "病假", "出差"):
            if kw in q:
                matched_leave = kw
                break
        days_m = re.search(r"(\d+(?:\.\d+)?)\s*天", q)
        hours_m = re.search(r"(\d+(?:\.\d+)?)\s*小时", q)
        if matched_leave == "丧假" and not any(k in q for k in ("直系亲属", "旁系亲属")):
            summary_bullets.append("请补充亲属关系，以便区分直系亲属与旁系亲属的丧假规定。")
            cited_ids.append("5.2.3.3")
        elif matched_leave == "事假" and (days_m or hours_m or "半天" in q or "分钟" in q or "个小时" in q):
            leave_result = personal_leave(q)
            if leave_result:
                detail = leave_result["details"]
                days, total = detail["effective_days"], detail["monthly_cumulative_days"]
                if days is None:
                    summary_bullets.append(leave_result["summary"])
                else:
                    summary_bullets.append(f"本次事假折算 {days:g} 天，**当月累计 {total:g} 天**。")
                    if days < 3 <= total:
                        summary_bullets.append("按本次时长由部门负责人审批。月累计已满 3 天，请向行政人事部确认是否还需报总经理。")
                    else:
                        summary_bullets.append("按本次时长，" + detail["approval_chain"] + "。")
                if detail["zero_perf_and_commission"]:
                    summary_bullets.append("累计已满 10 天，按手册当月无绩效及提成，同时涉及书面警告。")
                    cited_ids.append("4.2-3.1.2")
                elif detail["written_warning_triggered"]:
                    summary_bullets.append(f"累计已满 3 天，按手册涉及书面警告和扣减当月 **{detail['perf_deduction_pct']:g}% 绩效工资**。")
                elif "绩效" in q:
                    summary_bullets.append("按已提供记录，尚未达到月累计 3 天的绩效扣减条件。")
            else:
                summary_bullets.append("请补充本次事假时长和此前已请的天数，分开填写。")
            cited_ids.extend(["4.2-3.1.3", "4.2-3.1.4", "6.2.5.3"])
        elif matched_leave in ("事假", "病假", "出差") and not days_m and not hours_m:
            note, ids = {
                "事假": ("请提前 1 天在钉钉向部门负责人申请，审批通过后休假。", ["4.2-3.1", "4.2-3.1.4"]),
                "病假": ("请上传武汉市三级甲等及以上医院出具的有效证明，病假条须有医院印章。", ["4.2-3.2.1", "4.2-3.2.2", "4.2-3.2.3"]),
                "出差": ("请先向部门负责人报批，需延长行程时重新提交审批。", ["4.2-2.5.4", "4.2-2.5.5"]),
            }[matched_leave]
            summary_bullets.append(note)
            cited_ids.extend(ids)
            for g in detect_guardrails_from_text(q):
                sections.append("\n".join(_render_guardrail_markdown(g)))
        elif matched_leave:
            res = calc_leave_and_annual_leave(
                leave_type=matched_leave,
                is_immediate_family="旁系亲属" not in q,
                is_c_section="剖腹产" in q or "剖宫产" in q,
                days=float(days_m[1]) if days_m else None,
                hours=float(hours_m[1]) if hours_m else None,
            )
            extra_guardrails = detect_guardrails_from_text(q)
            seen_cats = {g["category"] for g in res["guardrails"]}
            merged_guardrails = list(res["guardrails"])
            for g in extra_guardrails:
                if g["category"] not in seen_cats:
                    merged_guardrails.append(g)
                    seen_cats.add(g["category"])

            if matched_leave == "病假":
                cited_ids.extend(["4.2-3.2.1", "4.2-3.2.2", "4.2-3.2.3"])
                summary_bullets.append("请提供武汉市三级以上甲等医院有效证明和盖有医院印章的病假条，拍照附在钉钉申请中。")
            if matched_leave == "出差":
                cited_ids.append("4.2-2.5.5(1)")
            if matched_leave == "产假" and "顺产" in q and ("剖腹产" in q or "剖宫产" in q):
                normal = calc_leave_and_annual_leave(leave_type="产假")["details"]["entitled_days"]
                summary_bullets.append(f"手册列出的顺产为 {normal} 天，剖腹产为 {res['details']['entitled_days']} 天。工龄条件请见下方提醒。")
            else:
                summary_bullets.append(res["summary"])
            block = []
            for alert in res["cross_chapter_alerts"]:
                block.append(f"- **办理提醒**　{alert['message']}")
            for g in merged_guardrails:
                block.append("")
                block.extend(_render_guardrail_markdown(g))
            sections.append("\n".join(block))
            cited_ids.extend(retriever.extract_clause_refs("\n".join(res["citations"])))
            if "commute_work_injury" in seen_cats:
                cited_ids.extend(["5.2.3.4-A", "1.2", "10.1"])
        elif any(k in q for k in ("处分", "警告", "记过", "加倍罚款", "屡教不改", "申诉")):
            scenarios = warning_scenarios(q)
            if scenarios:
                summary_bullets.extend(scenarios)
                cited_ids.extend(["6.2.6.1", "6.3.8"])
            elif "double_fine" in guard_types:
                summary_bullets.append("手册中有加倍罚款条款，实际适用请先核对下列依据，并联系行政人事部。")
            else:
                summary_bullets.append("请核对处分等级、通知日期和既往记录。仅凭当前提问无法判定个人处分结果。")
            block = ["### 申诉办理", "请及时向直接上级提交书面意见。条款 \u00606.4.2\u0060 的期限表述有差异，请向行政人事部核实。"]
            for g in detect_guardrails_from_text(q):
                block.extend(_render_guardrail_markdown(g))
            sections.append("\n".join(block))
            cited_ids.extend(["6.2.3", "6.2.9", "6.4.2", "1.2", "10.1"])
        elif not summary_bullets:
            hits = retriever.search(q, top_k=3)
            if hits:
                summary_bullets.append("以下为相关原文，尚未确认是否适用于你的情况。")
                for hit in hits:
                    sections.append(f"**{hit['clause_id']}（{hit['page']}）**　{hit['snippet']}")
                    cited_ids.append(hit["clause_id"])
            else:
                sections.append("### 检索提示\n\n未在《管理制度汇编》中定位到匹配的条款，请补充具体情形或制度名称。")
    for guard in guards:
        if not any(guard["policy_text_with_page"] in part for part in sections):
            sections.append("\n".join(_render_guardrail_markdown(guard)))
        cited_ids.extend(["1.2", "10.1"])

    final_parts: list[str] = []
    if summary_bullets:
        final_parts.append("### 结论速览\n" + "\n".join(f"- {b}" for b in summary_bullets))
    final_parts.extend(sections)
    answer_text = "\n\n".join(final_parts)

    citations = retriever.lookup_clauses(cited_ids, query_hint=q, max_items=16)
    oa_cards = select_oa_cards(q, answer_text)
    return answer_text, citations, oa_cards


def _resource_citations(resources: Any) -> list[dict[str, Any]]:
    """Expose only document metadata fit for the employee's source panel."""
    if not isinstance(resources, list):
        return []
    results = []
    for resource in resources:
        if not isinstance(resource, dict):
            continue
        name, content = resource.get("document_name"), resource.get("content")
        if not isinstance(name, str) or not name.strip() or not isinstance(content, str) or not content.strip():
            continue
        meta = resource.get("doc_metadata") or {}
        page = resource.get("page") or (meta.get("page") if isinstance(meta, dict) else None)
        results.append({
            "source_kind": "retrieval", "source_doc": name[:150], "section_title": name[:150],
            "clause_id": f"资料 {len(results)+1}",
            "page": f"p.{page}" if str(page).isdigit() else "摘录",
            "snippet": content.strip()[:700], "highlights": [],
        })
        if len(results) >= 6:
            break
    return results


class _ThinkStripper:
    """Incrementally strip `<think>...</think>` reasoning blocks across arbitrary SSE chunks."""

    OPEN = "<think>"
    CLOSE = "</think>"

    def __init__(self) -> None:
        self._buf = ""
        self._in_think = False
        self._trim_leading = False

    def feed(self, chunk: str) -> str:
        self._buf += chunk
        out: list[str] = []
        while self._buf:
            if self._in_think:
                idx = self._buf.find(self.CLOSE)
                if idx != -1:
                    self._buf = self._buf[idx + len(self.CLOSE) :]
                    self._in_think = False
                    self._trim_leading = True
                    continue
                # Retain tail in case `</think>` is split across chunks
                keep = len(self.CLOSE) - 1
                if len(self._buf) > keep:
                    self._buf = self._buf[-keep:]
                break

            if self._trim_leading:
                stripped = self._buf.lstrip()
                if not stripped:
                    self._buf = ""
                    break
                self._buf = stripped
                self._trim_leading = False

            idx = self._buf.find(self.OPEN)
            if idx != -1:
                if idx > 0:
                    out.append(self._buf[:idx])
                self._buf = self._buf[idx + len(self.OPEN) :]
                self._in_think = True
                continue

            # Keep only a suffix that could match a prefix of `<think>`
            lt = self._buf.rfind("<")
            if lt != -1 and self.OPEN.startswith(self._buf[lt:]):
                if lt > 0:
                    out.append(self._buf[:lt])
                    self._buf = self._buf[lt:]
                break
            out.append(self._buf)
            self._buf = ""
        return "".join(out)

    def flush(self) -> str:
        if self._in_think:
            self._buf = ""
            return ""
        rest = self._buf.lstrip() if self._trim_leading else self._buf
        self._buf = ""
        self._trim_leading = False
        return rest


async def _proxy_dify_streaming(
    *,
    dify_url: str,
    api_key: str,
    user: AuthUser,
    query: str,
    topic_id: str,
    conversation_id: str,
    retriever: LocalPolicyRetriever,
    local_available: bool = True,
) -> AsyncIterator[tuple[str, dict[str, Any]]]:
    """Stream real Dify /v1/chat-messages SSE responses without exposing API keys."""
    payload: dict[str, Any] = {
        "inputs": {"topic_id": topic_id, "user_dept": ",".join(user.departments)},
        "query": query,
        "response_mode": "streaming",
        "user": user.user_id,
    }
    if conversation_id and not conversation_id.startswith("local_"):
        payload["conversation_id"] = conversation_id

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    collected_answer: list[str] = []
    stages_ms = {}
    stage_names = {"kr": "retrieval", "llm_router": "routing", "code_calc": "calculation", "llm_answer": "generation"}
    stripper = _ThinkStripper()
    citations = []
    out_conversation_id = conversation_id
    out_message_id = f"msg_{uuid.uuid4().hex[:10]}"

    async with httpx.AsyncClient(timeout=60.0) as client:
        async with client.stream("POST", f"{dify_url}/chat-messages", headers=headers, json=payload) as resp:
            resp.raise_for_status()
            async for raw_line in resp.aiter_lines():
                line = raw_line.strip()
                if not line or not line.startswith("data:"):
                    continue
                data_str = line[5:].strip()
                if data_str == "[DONE]":
                    break
                try:
                    chunk = json.loads(data_str)
                except json.JSONDecodeError as exc:
                    raise RuntimeError("上游发送了无效的数据帧") from exc
                if chunk.get("conversation_id"):
                    out_conversation_id = str(chunk["conversation_id"])
                if chunk.get("message_id"):
                    out_message_id = str(chunk["message_id"])

                ev = chunk.get("event", "")
                if ev == "node_finished" and isinstance(chunk.get("data"), dict):
                    node = chunk["data"]
                    stage = stage_names.get(str(node.get("node_id")))
                    seconds = node.get("elapsed_time")
                    if stage and type(seconds) in (float, int) and 0 <= seconds <= 3600:
                        stages_ms[stage] = stages_ms.get(stage, 0) + round(seconds * 1000)
                elif ev in {"message", "agent_message"} and chunk.get("answer"):
                    visible = stripper.feed(str(chunk["answer"]))
                    if visible:
                        collected_answer.append(visible)
                        yield "delta", {"text": visible}
                elif ev == "error":
                    raise RuntimeError(str(chunk.get("message") or "Dify upstream error"))
                elif ev == "message_end":
                    metadata = chunk.get("metadata") or {}
                    if isinstance(metadata, dict):
                        citations = _resource_citations(metadata.get("retriever_resources"))
                    break
            else:
                # Socket EOF alone is not proof that the answer is complete.
                raise RuntimeError("上游未返回结束标记")

    tail = stripper.flush()
    if tail:
        collected_answer.append(tail)
        yield "delta", {"text": tail}

    full_text = "".join(collected_answer)
    if not full_text.strip():
        raise RuntimeError("未收到有效回答")
    if topic_id == "general_policy" and local_available:
        handbook_citations = retriever.answer_citations(full_text, query, citations)
        if handbook_citations:
            citations = handbook_citations
    oa_cards = select_oa_cards(query, full_text) if topic_id == "general_policy" else []
    yield "done_payload", {
        "stages_ms": stages_ms,
        "message_id": out_message_id,
        "conversation_id": out_conversation_id,
        "answer_text": full_text,
        "citations": citations,
        "oa_cards": oa_cards,
    }


async def stream_chat_events(
    *,
    settings: GatewaySettings,
    retriever: LocalPolicyRetriever,
    user: AuthUser,
    query: str,
    topic_id: str,
    conversation_id: str = "",
    prefer_rules: bool = False,
    local_available: bool = True,
    aftersales_departments: Iterable[str] | None = None,
) -> AsyncIterator[dict[str, Any]]:
    """Produce normalized structured events for SSE streaming + audit persistence."""
    authorized = get_authorized_topics(user, aftersales_departments=aftersales_departments)
    if topic_id not in TOPICS or topic_id not in authorized:
        raise PermissionError(f"当前账号无权访问专题 {topic_id}")

    t0 = time.perf_counter()
    message_id = f"msg_{uuid.uuid4().hex[:10]}"
    api_key = settings.dify_key_for_topic(topic_id)

    def meta(engine: str) -> dict[str, Any]:
        return {
            "event": "meta",
            "data": {
                "message_id": message_id,
                "topic_id": topic_id,
                "topic_name": TOPICS[topic_id].name,
                "engine_mode": engine,
            },
        }

    managed = prefer_rules or settings.auth_mode == "dingtalk"
    eligible = topic_id == "general_policy" and managed
    parts = question_parts(query, retriever) if eligible else [query]
    use_rules = eligible and bool(local_intent(parts[0], retriever))
    if not local_available and (use_rules or not api_key):
        yield meta("policy_rules" if use_rules else "local_fallback")
        yield {"event": "error", "data": {"message": "当前无法确认制度版本，已暂停本地试算和引文。请稍后重试或联系行政人事部核实。"}}
        return
    mixed = use_rules and len(parts) == 2 and not local_intent(parts[1], retriever)
    if api_key and (not use_rules or mixed):
        prefix, local_refs, local_cards = "", [], []
        if mixed:
            first, local_refs, local_cards = _answer_one(parts[0], topic_id, retriever)
            prefix = first + "\n\n### 第二个问题\n"
        started = False
        try:
            async for kind, body in _proxy_dify_streaming(
                dify_url=settings.dify_base_url,
                api_key=api_key,
                user=user,
                query=remote_text(parts[-1]) if eligible else parts[-1],
                topic_id=topic_id,
                conversation_id=conversation_id,
                retriever=retriever,
                local_available=local_available,
            ):
                if kind == "delta":
                    if not started:
                        started = True
                        yield meta("dify_live")
                        if prefix:
                            yield {"event": "delta", "data": {"text": prefix}}
                    yield {"event": "delta", "data": body}
                elif kind == "done_payload":
                    if prefix:
                        body["answer_text"] = prefix + body["answer_text"]
                        body["citations"] = list({c["clause_id"]: c for c in local_refs + body["citations"]}.values())
                        body["oa_cards"] = list({c["card_id"]: c for c in local_cards + body["oa_cards"]}.values())
                    latency_ms = int((time.perf_counter() - t0) * 1000)
                    yield {
                        "event": "sources",
                        "data": {"citations": body["citations"], "oa_cards": body["oa_cards"]},
                    }
                    yield {
                        "event": "done",
                        "data": {
                            "message_id": body["message_id"] or message_id,
                            "conversation_id": body["conversation_id"],
                            "engine_mode": "dify_live",
                            "mixed": mixed,
                            "latency_ms": latency_ms,
                            "stages_ms": body.get("stages_ms", {}),
                            "answer_text": body["answer_text"],
                        },
                    }
                    return
            raise RuntimeError("上游响应不完整")
        except Exception:
            if started:
                yield {"event": "error", "data": {"message": "回答中途断开，以上内容不完整，请重试。"}}
                return
            if not settings.dify_fallback_on_error or not local_available:
                yield meta("dify_live")
                yield {"event": "error", "data": {"message": "问答服务暂时不可用，请稍后重试。"}}
                return

    # Local deterministic engine (offline / fallback)
    answer_text, citations, oa_cards = build_local_fallback_answer(query, topic_id, retriever)
    mode = "policy_rules" if use_rules and not mixed else "local_fallback"
    yield meta(mode)
    inputs = None
    if topic_id == "general_policy" and re.search("迟到|早退|旷工|漏卡|漏打卡", query):
        facts = attendance_facts(normalized(query))
        inputs = {"late": facts.late[:62], "early": facts.early[:62],
                  "missed": facts.missed, "makeup": facts.makeup, "absence": facts.absence}

    yield {"event": "delta", "data": {"text": answer_text}}

    latency_ms = int((time.perf_counter() - t0) * 1000)
    yield {"event": "sources", "data": {"citations": citations, "oa_cards": oa_cards}}
    yield {
        "event": "done",
        "data": {
            "message_id": message_id,
            "conversation_id": conversation_id or f"local_{uuid.uuid4().hex[:8]}",
            "engine_mode": mode,
            "attendance": inputs,
            "latency_ms": latency_ms,
            "answer_text": answer_text,
        },
    }
