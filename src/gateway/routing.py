"""Route explicit calculations locally. Text, exceptions and appeals require retrieval."""
import re

from .rule_inputs import normalized


def local_intent(q, kb):
    text = normalized(q)
    if re.search(
        r"免罚|能否免|能免|豁免|特殊情况|申诉|异议|仲裁|追讨|被拒|驳回|拒绝|报销|补贴|夜宵|餐补|住宿|"
        r"没发|未发|拖欠|不发|拒付|投诉|辞退|工伤|事故|受伤|解除|赔偿|欠薪|转正|离职|撤销|取消|"
        r"怎么办理|什么材料|能否不|必须加班|调休|抵扣假|年假抵|抵年假|审批进度|找谁|补签|怎么查", text
    ):
        return ""
    duration = re.search(r"\d\s*(?:个?小时|天|分|次)|半天", text)
    if re.search("迟到|早退|旷工|漏卡|漏打卡", text):
        if re.search("旷工", text) and not re.search("扣|工资|薪|试算|迟到|早退|漏卡",text):
            return ""
        if re.search("原因|怎么处理|证明|怎么办|流程|上限|定义|规定", text) and not re.search("扣多少|怎么扣|合计扣|试算",text):
            return ""
        explicit = re.search("扣|罚多少|罚款|多少钱|试算|核算|怎么算|改成|换成|改为", text)
        if explicit and (duration or re.search("扣多少钱|怎么扣|试算", text)):
            return "attendance"
    if re.search("年假|年休假", text) and re.search("几天|多少天|核算|试算|还能休|能休多久",text):
        if re.search("提前|办理|申请|审批|申报|通知|跨年|顺延|过期|有效期",text):
            return ""
        return "annual"
    if "加班" in text and re.search("加班费|算加班|试算|多少|怎么算|元/小时", text) and (
            duration or "试算" in text):
        return "overtime"
    if ("事假" in text and duration
            and re.search("累计|一共|前面|上次|此前|之前|先前|再请|绩效|试算|怎么算|算几天|扣|折算|合计", text)
            and not re.search("流程|材料|是否允许|能不能请", text)):
        return "personal"
    if "出差" in text and re.search(r"\d\s*天", text) and re.search("批准|审批|报批|谁批", text):
        return "travel"
    if "警告" in text and len(re.findall(r"\d{4}年\d{1,2}月\d{1,2}日", text)) >= 2 and "升级" in text:
        return "warning"
    return ""


def question_parts(query, kb):
    """Separate independent requests, preserving facts needed by the same calculation."""
    parts = [s.strip(" ，,。") for s in re.split(
        r"[？?；;]+|另外(?:想问|请问)?|还有个问题|顺便问(?:下|一下)?|[，,](?=(?:住宿费|餐补|差旅费|夜宵|会议室))", query)]
    parts = [s for s in parts if s]
    if not 2 <= len(parts) <= 4:
        return [query]
    intents = [local_intent(s, kb) for s in parts]
    if not all(intents):
        if len(parts) == 2 and intents.count("") == 1:
            unknown = intents.index("")
            extra = parts[unknown]
            independent = (re.search("另外|顺便问|还有个问题", query) or
                           re.search("怎么|如何|哪里|谁能|哪儿|住宿|餐补|报销|会议室|几点|上限", extra))
            if independent and not re.search(
                r"^(?:如果|那|假如|是否|还要|还需|会不会|会被|可以)|工资|扣款|审批|绩效|工龄|超出|开会|警告|补登", extra
            ):
                if re.search("出差",parts[1-unknown]) and re.match("住宿|餐补",extra):
                    extra = "出差" + extra
                return [parts[1-unknown], extra]
        return [query]
    if len(set(intents)) == 1 or set(intents) <= {"annual", "attendance", "overtime"}:
        return [query]
    return parts

