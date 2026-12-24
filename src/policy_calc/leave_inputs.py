"""Shared parsing for gateway and the generated offline Dify sandbox."""
import re

from .calculator import calc_leave_and_annual_leave

_SMALL = dict(zip("零一二三四五六七八九十两", (0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 2)))


def normalized(query: str) -> str:
    def number(m):
        raw = m[0]
        if "十" in raw:
            tens, units = raw.split("十")
            return str(_SMALL.get(tens, 1) * 10 + _SMALL.get(units, 0))
        return str(_SMALL[raw])

    q = re.sub(r"(?<![零一二三四五六七八九十百])(?:[一二三四五六七八九]?十[一二三四五六七八九]?|[零一二三四五六七八九两])"
               r"(?=\s*(?:次|年|天|小时|分钟|个?半小时|个小时))", number, query)
    q = re.sub(r"(\d+)个?半小时", lambda m: f"{int(m[1]) + 0.5}小时", q)
    q = re.sub(r"(\d+)小时半", lambda m: f"{int(m[1]) + 0.5}小时", q)
    q = re.sub(r"(?<![个\d])半个?小时", "30分钟", q).replace("半天事假", "0.5天事假")
    return q



_DURATION = re.compile(
    r"(?<![\d.-])(\d{1,4}(?:\.\d+)?)\s*(天|个?小时|分钟)(?:\s*(\d{1,2})分(?:钟)?)?"
)


def personal_leave(q: str) -> dict | None:
    """Resolve one application, earlier time and a possible reported total separately."""
    q = normalized(q).replace("半天", "0.5天")
    groups = {"prior": [], "current": [], "total": []}
    previous_end = 0
    for m in _DURATION.finditer(q):
        prefix = q[previous_end:m.start()]
        previous_end = m.end()
        if re.search(r"提前\s*$|工作满\s*$|上个?月|去月|下个?月", prefix):
            continue
        value = float(m[1])
        if m[3] and ("小时" not in m[2] or int(m[3]) >= 60 or "." in m[1]):
            return None
        if m[2] == "分钟":
            value /= 60
        elif m[3]:
            value += int(m[3]) / 60
        if value <= 0:
            return None
        marks = re.findall("之前|先前|前面|此前|原来|已经请|已请|请过|上次|这次|本次|现在|今天|又请|再请|累计|合计", prefix)
        if re.search(r"^[，,。；;\s]*(?:现在|今天|本次|这次)?(?:再请|又请)", q[m.end():]):
            kind = "prior"
        elif any(x in marks for x in ("之前","先前","前面","此前","原来","上次")):
            kind = "prior"
        elif "累计" in marks or "合计" in marks:
            kind = "total"
        elif any(x in marks for x in ("这次","本次","现在","今天","又请","再请")):
            kind = "current"
        else:
            kind = "prior" if marks else "current"
        item = {"days" if m[2] == "天" else "hours": value}
        groups[kind].append(calc_leave_and_annual_leave(leave_type="事假", **item)["details"]["effective_days"])
    prior, current, total = groups["prior"], groups["current"], groups["total"]
    if len(current) > 1 or len(total) > 1 or len(prior) > 1 or re.search(r"或(?:者)?\s*\d", q):
        return None
    aggregate_only = not current
    if aggregate_only:
        if prior and total or not (prior or total):
            return None
        if prior and re.search("再请|又请|本次|这次|现在请", q):
            return None
        current = prior or total
        prior = []
    cumulative = sum(prior) + current[0]
    if (total and total[0] != cumulative) or cumulative > 31:
        return None
    result = calc_leave_and_annual_leave(leave_type="事假", days=current[0], monthly_cumulative_days=cumulative)
    if aggregate_only:
        result["details"]["effective_days"] = None
        result["details"]["approval_chain"] = None
        result["summary"] = f"按已提供记录，当月事假累计 {cumulative:g} 天。本次审批需按实际申请时长核对。"
    return result
