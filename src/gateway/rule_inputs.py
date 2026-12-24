"""Parse explicitly stated attendance and leave facts without inferring missing pay or dates."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
import re

from policy_calc import calc_disciplinary_escalation
from policy_calc.leave_inputs import normalized


@dataclass
class Attendance:
    late: list[float] = field(default_factory=list)
    early: list[float] = field(default_factory=list)
    salary: float | None = None
    absence: float = 0.0
    missed: int = 0
    makeup: int | None = None
    issue: str = ""


def attendance_facts(q: str) -> Attendance:
    facts = Attendance()
    segments = re.split(r"(迟到|早退|加班|请假|事假|病假|漏卡)", q)
    for index in range(1, len(segments), 2):
        action, segment = segments[index:index+2]
        if action not in ("迟到", "早退"):
            continue
        pattern = r"(?<![-\d.])(\d{1,5}(?:\.\d+)?)\s*(?:个?小时(?:\s*(\d{1,2})\s*分(?:钟)?)?|(分钟|分))"
        minutes = [float(n) if unit else float(n) * 60 + int(extra or 0)
                   for n, extra, unit in re.findall(pattern, segment)]
        count = re.search(r"(?<![\d.])(\d+)\s*次", segment)
        if not count and re.search("每次|各|均为", segment):
            count = re.search(r"(\d{1,2})次\s*$", segments[index-1])
        if count and re.search(r"各\s*[2-9]\d*\s*次", segment):
            facts.issue = "请逐次列出迟到或早退的时长。"
        if count and len(minutes) > 1 and len(re.findall(r"(?<!\d)1次", segment)) == len(minutes):
            count = None
        if count and not re.search(r"各\s*\d+\s*次", segment):
            n = int(count[1])
            if n > 62 or not n or (len(minutes) != n and len(minutes) != 1):
                facts.issue = "请逐次列出迟到或早退的时长。"
            elif n > 1 and len(minutes) == 1:
                if re.search(r"每次|都是|各|均为|每回", segment) or re.search(r"(分钟|小时)\s*\d+次", segment):
                    minutes *= n
                else:
                    facts.issue = "请确认时长是每次的时长还是合计，并逐次填写。"
        if any(m <= 0 or m > 1440 for m in minutes) or len(minutes) > 62:
            facts.issue = "请核对单次时长和当月记录数。"
        (facts.late if action == "迟到" else facts.early).extend(minutes)
    if re.search(r"扣|工资|薪", q):
        absent = re.search(r"旷工(?:了)?\s*(半|\d{1,2}(?:\.5)?)\s*天", q)
        if absent and (facts.late or facts.early) and not re.search(r"(?:另外|另有|另|还有)旷工", q):
            if not re.search(r"(?:折算|算作|视为|折为|算)旷工", q):
                facts.issue = "请确认旷工天数是否包含迟到或早退折算，再分开填写。"
        elif absent:
            facts.absence = 0.5 if absent[1] == "半" else float(absent[1])
            if not 0 < facts.absence <= 31:
                facts.issue = "请核对后重新填写当月旷工天数。"
    salary = re.search(r"(?:底薪|基本工资|月薪)\s*(?:为|是)?\s*(\d{1,9}(?:\.\d+)?)(?![\d.万千])", q)
    if salary:
        facts.salary = float(salary[1])
    missed = re.search(r"漏(?:打)?卡(?:了)?\s*(\d{1,3})\s*次|(\d{1,3})\s*次漏卡", q)
    if missed:
        facts.missed = int(missed[1] or missed[2])
        tail = q[missed.end():]
        made = re.search(r"(?<![没未不])补(?:登|卡)(?:了|成功)?\s*(\d{1,3})\s*次|(\d{1,3})\s*次(?:已|已经|走流程|完成|办理|申请|已完成)*补(?:登|卡)", tail)
        left = re.search(r"(\d{1,3})\s*次(?:没|未|没有)补|(?:未|没)补(?:登|卡)(\d{1,3})次", tail)
        remaining = int(left[1] or left[2]) if left else None
        if made:
            facts.makeup = int(made[1] or made[2])
        elif remaining is not None:
            facts.makeup = facts.missed - remaining
        elif re.search("都没|都未|没有补|未补|没补", tail):
            facts.makeup = 0
        elif re.search("都补|全部补|全补", tail):
            facts.makeup = facts.missed
        if facts.makeup is not None and (not 0 <= facts.makeup <= facts.missed or
                (remaining is not None and facts.makeup + remaining != facts.missed)):
            facts.issue = "已补登、未补登次数与漏卡总数不符，请核对后重新填写。"
    return facts


def warning_scenarios(q: str) -> list[str]:
    groups = {}
    for year, month, day, level in re.findall(
            r"(\d{4})[年/-](\d{1,2})[月/-](\d{1,2})日?[^，。？年月]{0,20}?(书面警告|口头警告)", q):
        try:
            groups.setdefault(level, []).append(date(int(year), int(month), int(day)))
        except ValueError:
            return ["日期无效，请核对处分通知中的年月日。"]
    answers = []
    for level, dates in groups.items():
        if len(dates) < 2 or min(dates).year < 2:
            continue
        dates.sort()
        d = calc_disciplinary_escalation(level, dates[-1],
            prior_records=[{"date": v.isoformat(), "level": level} for v in dates[:-1]])["details"]
        if d["reset_over_12m_applied"]:
            outcome = "间隔超过 12 个月，不按累计升级"
        else:
            outcome = f"试算为{d['resulting_label']}，绩效扣减比例 {d['perf_deduction_pct']:g}%"
        answers.append(f"{level}（{dates[-2]} 至 {dates[-1]}）按当前规则{outcome}。")
    return answers
