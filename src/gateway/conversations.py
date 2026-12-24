"""Short-lived, employee- and topic-bound context for local and Dify turns."""
from collections import OrderedDict
from dataclasses import dataclass
import re
import secrets
import time

from .config import mask_sensitive_text

_SUBJECT = re.compile("试用期|转正|早退|迟到|漏卡|补卡|旷工|年休假|年假|事假|病假|产假|陪产假|护理假|加班|出差|离职|工伤|表彰|申诉|年终奖|上班时间|下班时间")
_FOLLOW = re.compile("^(那|这|如果|所以|还|能|可以|再|又|要是|换成|改成|改为|怎么算|怎么办|需要|谁|多少|为什么|怎么|几天|提前|刚才|上面|第二|[0-9])")


@dataclass(frozen=True)
class Context:
    subject: str = ""
    upstream: str = ""
    expires: float = 0


class Conversations:
    def __init__(self, limit=1024, lifetime=900):
        self.items = OrderedDict()
        self.limit, self.lifetime = limit, lifetime

    def begin(self, user, topic, handle, query):
        owner = (user.auth_source, user.user_id, topic)
        ctx = self.items.get((*owner, handle), Context())
        if ctx.expires <= time.monotonic():
            ctx = Context()
        subject = _SUBJECT.search(query) if topic == "general_policy" else None
        name = subject[0] if subject else ""
        if ctx.subject and _FOLLOW.search(query) and (not name or name == "申诉"):
            name = ctx.subject
            if not ctx.upstream:
                query = f"关于{name}，{query}"
        # Never pass another user's handle or a pre-calculation online conversation upstream.
        upstream = ctx.upstream if not name or not ctx.subject or name == ctx.subject else ""
        handle = handle if ctx.expires else "chat_" + secrets.token_urlsafe(18)
        return (*owner, handle), name or ctx.subject, upstream, query

    def finish(self, key, subject, data, mixed=False):
        upstream = data.get("conversation_id", "") if data["engine_mode"]=="dify_live" and not mixed else ""
        self.items[key] = Context(subject, upstream, time.monotonic() + self.lifetime)
        self.items.move_to_end(key)
        while len(self.items) > self.limit:
            self.items.popitem(last=False)
        data["conversation_id"] = key[-1]


def remote_text(query):
    # Personal income and contact numbers are unnecessary for policy retrieval.
    if "试用期" in query and "转正" in query and re.search("辞职|离职",query):
        query += "（请分别检索试用期和正式员工的辞职申请、提前通知期限，分两种情况对照回答。）"
    if re.search("底薪|月薪|工资|薪资|年薪|收入", query):
        return mask_sensitive_text(query)
    return re.sub(r"(?<!\d)(?:1[3-9]\d{9}|\d{17}[\dXx])(?!\d)", "***", query)

