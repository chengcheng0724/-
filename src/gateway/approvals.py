"""Read employee-visible DingTalk forms. Never create or submit instances."""
import asyncio
from collections import OrderedDict, defaultdict
import re
import time
from urllib.parse import parse_qs, urlsplit

import httpx

from .config import OA_CARDS_CATALOG

ENDPOINT = "https://api.dingtalk.com/v1.0/workflow/processes/userVisibilities/templates"
NAMES = {
    "oa_special_attendance": ("特殊考勤说明", "补卡", "考勤补卡", "漏卡补登"),
    "oa_annual_leave": ("年假", "年休假", "带薪年假", "带薪年休假"),
    "oa_leave_general": ("请假", "员工请假"),
    "oa_overtime": ("加班", "加班事前申报"),
    "oa_business_trip": ("出差", "出差报批"),
    "oa_disciplinary_appeal": ("考勤与违纪申诉", "违纪申诉", "处分申诉"),
}
LABELS = {
    "manual": "仅使用已配置的入口",
    "visible": "已核对当前账号可见的审批模板",
    "permission": "当前应用缺少工作流表单读取权限 Workflow.Form.Read",
    "denied": "钉钉未允许读取审批模板，请检查应用权限和可见范围",
    "unavailable": "暂时无法读取钉钉审批模板，未匹配的入口保留办理指南",
}
LEAVE_FORMS = {
    "leave_half": "请假申请0.5天",
    "leave_short": "请假申请1-3天",
    "leave_long": "请假申请3天以上",
}


def bound_forms(forms, codes, corp_id):
    """Only use reviewed templates returned for this user, with the original DingTalk URL."""
    links = {}
    choices = []
    for key, code in codes.items():
        candidates = [f for f in forms if f.get("processCode") == code]
        if len(candidates) != 1 or list(codes.values()).count(code) != 1:
            continue
        form = candidates[0]
        url = form.get("url") or ""
        try:
            parts = urlsplit(url)
        except ValueError:
            continue
        params = parse_qs(parts.query, keep_blank_values=True)
        if (parts.scheme != "https" or parts.netloc != "aflow.dingtalk.com"
                or parts.path != "/dingtalk/mobile/homepage.htm" or not corp_id
                or params.get("corpid") != [corp_id] or params.get("processCode") != [code]
                or re.search(r"[\s\\\x00-\x1f]",url)):
            continue
        if key in LEAVE_FORMS:
            if form.get("name") == LEAVE_FORMS[key]:
                choices.append({"title": LEAVE_FORMS[key], "deeplink": url})
        elif key == "oa_special_attendance" and form.get("name") == "补卡申请（新）":
            links[key] = url
        elif key in match_forms([form]):
            links[key] = url
    if choices:
        order = list(LEAVE_FORMS.values())
        choices.sort(key=lambda c: order.index(c["title"]))
        links["oa_leave_general"] = links["oa_annual_leave"] = choices
    return links


def match_forms(forms):
    candidates = defaultdict(set)
    titles = {c["title"]: c["card_id"] for c in OA_CARDS_CATALOG}
    for key, names in NAMES.items():
        for name in names:
            for suffix in ("", "单", "申请", "申请单", "审批", "审批单"):
                titles[name + suffix] = key
    for form in forms:
        name = re.sub(r"\s+", "", form.get("name") or "")
        key = titles.get(name)
        if not key:
            continue
        url = (form.get("url") or "").strip()
        try:
            parts = urlsplit(url)
            valid = (parts.scheme == "https" and parts.hostname in {
                "aflow.dingtalk.com", "oa.dingtalk.com", "applink.dingtalk.com"
            } and not parts.username and not parts.password and parts.port in (None,443)
                and not re.search(r"[\s\\\x00-\x1f]",url))
        except ValueError:
            valid = False
        candidates[key].add(url if valid else "")
    return {key: next(iter(urls)) for key, urls in candidates.items() if len(urls)==1 and "" not in urls}


class ApprovalDirectory:
    def __init__(self, cfg, directory):
        self.cfg = cfg
        self.directory = directory
        self.cache = OrderedDict()
        self.locks = [asyncio.Lock() for _ in range(32)]

    async def lookup(self, user, refresh=False):
        manual = self.cfg.oa_links
        if user.auth_source != "dingtalk" or not self.directory.is_configured or len(manual)==len(NAMES):
            return manual, LABELS["manual"]
        uid = user.user_id
        async with self.locks[hash(uid) % len(self.locks)]:
            expiry, forms, status = self.cache.get(uid, (0, {}, "unavailable"))
            if refresh or time.monotonic() >= expiry:
                try:
                    forms, status = await asyncio.wait_for(self._read(uid), timeout=4)
                except (httpx.HTTPError, TimeoutError, ValueError, KeyError, TypeError, AttributeError, RuntimeError):
                    forms, status = {}, "unavailable"
                ttl = 300 if status=="visible" else 60
                self.cache[uid] = (time.monotonic()+ttl, forms, status)
                self.cache.move_to_end(uid)
                if len(self.cache) > 1024:
                    self.cache.popitem(last=False)
            return {**forms, **manual}, LABELS[status]

    async def _read(self, uid):
        forms, cursor = [], 0
        async with httpx.AsyncClient(follow_redirects=False,timeout=3) as client:
            token = await self.directory._get_app_access_token(client)
            for _ in range(20):
                response = await client.get(ENDPOINT, params={"userId":uid,"nextToken":cursor,"maxResults":100},
                                            headers={"x-acs-dingtalk-access-token":token})
                if response.status_code==403:
                    return {}, "permission" if "Workflow.Form.Read" in response.text else "denied"
                response.raise_for_status()
                result = response.json()["result"]
                forms.extend(result["processList"])
                cursor = result.get("nextToken")
                if cursor in (None, "", 0, "0", -1, "-1"):
                    if self.cfg.oa_processes:
                        return bound_forms(forms, self.cfg.oa_processes, self.cfg.dingtalk_corp_id), "visible"
                    return match_forms(forms), "visible"
        raise ValueError("Incomplete approval list")
