"""Independent, conservative diagnostics for employee-visible answers. No model or network."""
import re
import unicodedata

DIMENSIONS = {"facts": "关键事实", "sources": "原文引用", "guards": "三段提醒结构",
              "relevance": "相关性", "expression": "表达与标识"}


def normalize(text):
    return re.sub(r"[\s*`]+", "", unicodedata.normalize("NFKC", text))


def contains(text, token):
    """Match complete numeric values; do not treat 16 months as 6, or 3.5 days as 5."""
    token = normalize(token)
    if not re.search(r"\d", token):
        return token in text
    pattern = re.sub(r"\d+(?:\.\d+)?", lambda m: r"(?<![\d.])" + re.escape(m[0]) +
                     (r"(?:\.0+)?" if "." not in m[0] else "") + r"(?!\d|\.\d)", re.escape(token))
    if "." in token:
        pattern = r"(?<![\d.])" + re.escape(token) + r"(?!\d|\.\d)"
    return bool(re.search(pattern, text))


def verified_refs(citations, retriever):
    refs = set()
    for c in citations:
        cid = c.get("clause_id")
        original = retriever.by_id.get(cid)
        if original and original.page == c.get("page") and original.text == c.get("snippet"):
            refs.update((cid, original.page))
            if end := re.search(r"\[接 p\.(\d+)\]", original.text):
                refs.add(original.page + "-" + end[1])
    return refs


def has_forbidden(text, term):
    if term == "50元":
        return any(not re.search(r"(?:不再?|未|无需|没有)(?:叠加|加收|另收|另扣|含|另行收取)(?:早退)?$", text[:m.start()])
                   for m in re.finditer(r"(?<![\d.])50(?:\.0+)?元", text))
    return contains(text, term)


def assess_answer(case, answer, citations, retriever=None):
    if retriever is None:
        from gateway.config import GatewaySettings
        from gateway.retriever_local import LocalPolicyRetriever
        retriever = LocalPolicyRetriever(GatewaySettings().kb_markdown_path)
    result = {key: [] for key in DIMENSIONS}
    key = case["id"]
    text = re.sub(r"(?<=\d)[—–−~至](?=\d)", "-", normalize(answer))
    text = text.replace("尚未收录", "暂未收录")
    facts = result["facts"]
    for token in case["must_include"]:
        if token == "500以上" and contains(text, "500元以上"):
            continue
        if not contains(text, token):
            facts.append("缺少" + token)
    for token in case["must_not_include"]:
        if has_forbidden(text, token):
            facts.append("核对禁用表达" + token)
    refs = verified_refs(citations, retriever)
    for token in case["expected_citations"]:
        if token not in refs:
            result["sources"].append(token)
    if case["expected_guardrail_categories"]:
        for label, pattern in [
            ("制度与页码", r"(?:制度|手册).{0,80}(?:p\.\d+|第\d+页)"),
            ("优先原则与基准", r"(?:法律|法规).{0,18}(?:优先|为准).{0,220}(?:法定|条例|规定|法律|劳动法)|法定.{0,80}法律法规优先"),
            ("人工确认", r"(?:行政人事部.{0,26}(?:核实|核定|确认|复核|沟通)|请.{0,16}行政人事部)"),
        ]:
            if not re.search(pattern, text):
                result["guards"].append(label)
    # Condition and polarity matter even when all expected numbers occur in the answer.
    if key in {"G-07","G-09","G-10"}:
        expected = {"G-07":180, "G-09":100, "G-10":30}[key]
        totals = re.findall(r"(?:直接扣款(?:合计)?|扣款合计|合计扣款)(?:为|是|:|共计)?(\d+(?:\.\d+)?)元", text)
        if not totals or any(float(t) != expected for t in totals):
            facts.append("直接扣款总额需复核")
    if key in {"G-07","G-16"}:
        days = 3 if key == "G-07" else 5
        for label, marker, value in [("公司","公司(?:现行)?制度口径|公司制度|本司工龄",days),
                                     ("法定","法定(?:基准)?口径|法定基准|法定年假",10)]:
            found = re.search(rf"(?:{marker})(?:(?!公司制度|法定基准|法定口径)[^。;]){{0,42}}?(?<![\d.])(\d+)天", text)
            if not found or int(found[1]) != value:
                facts.append(label+"天数需复核")
    if key == "G-11" and (not re.search(r"累计.{0,8}(?<!\d)3\.5天", text)
                           or re.search(r"不(?:会)?(?:触发|扣罚|扣减)", text)):
        facts.append("当月累计或绩效提示有冲突")
    if key == "G-08" and not re.search(r"(?:提供|补充|填写).{0,12}(?:工资|底薪)", text):
        facts.append("未提示补充工资")
    if key == "G-01" and re.search("工伤|电动车|交通事故", text):
        result["relevance"].append("无关通勤提醒")
    if not case["expected_guardrail_categories"] and "法律法规优先总原则" in text:
        result["relevance"].append("核对额外合规提示")
    if re.search(r"\b(?:F\d{2}|M\d+-\d+|general_policy|aftersales_tech)\b|<think>|therefore|核算函数报错", answer, re.ASCII):
        result["expression"].append("内部标识或异常用语")
    if len(text) > 400 and case["category"] == "policy_qa":
        result["expression"].append("简单答复过长")
    return result

