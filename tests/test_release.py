"""Cross-engine, policy drift, approval visibility and release tests."""
import json
from pathlib import Path
import pytest
import httpx
from fastapi.testclient import TestClient
from gateway.app import create_app
from gateway.config import GatewaySettings
from scripts.run_v1_eval import _parse_sse


@pytest.fixture
def gateway(tmp_path, monkeypatch):
    cfg = GatewaySettings(db_path=tmp_path/"test.db", dify_general_api_key="test-key", dify_fallback_on_error=False)
    client = TestClient(create_app(cfg))
    sent = []
    orig = httpx.AsyncClient
    def answer(request):
        sent.append(json.loads(request.content))
        frames = [{"event":"message","answer":"请核对制度 3.2.2","conversation_id":"uuid-demo"},
                  {"event":"message_end"}]
        return httpx.Response(200, text="".join("data: "+json.dumps(x)+"\n\n" for x in frames))
    monkeypatch.setattr("gateway.dify_proxy.httpx.AsyncClient",lambda **kw:orig(transport=httpx.MockTransport(answer), **kw))
    def ask(query, previous="", user="emp_normal", topic="general_policy"):
        t=client.post("/api/auth/login",json={"mock_user_id":user}).json()["access_token"]
        r=client.post("/api/chat/stream",headers={"Authorization":"Bearer "+t},
                      json=dict(query=query,prefer_rules=True,conversation_id=previous,topic_id=topic))
        assert r.status_code==200
        parsed=_parse_sse(r.text)
        assert parsed["complete"]
        return parsed,json.loads(r.text.split("event: done\ndata: ")[-1])["conversation_id"]
    return ask,sent,client


@pytest.mark.parametrize("q",[
    "试用期最长几个月？","表现好试用期最短多久能转正","年假申请被拒怎么申诉","试用期离职要提前几天",
    "加班费没发怎么申诉","周末加班4小时夜宵能报销吗","几点下班","年终奖具体公式是什么","高温补贴多少钱",
    "本周加班4小时，我能拒绝吗","以前旷工过，重新入职工龄怎么算？",
    "请年假需要提前几天说", "事假2天要什么材料", "迟到20分钟因为送同事去医院能免罚吗",
    "迟到20分钟会影响转正吗", "早退10分钟能用调休抵吗", "事假2天能用年假抵吗",
    "上周出差4天的审批进度怎么查", "漏卡1次找谁补签", "加班4小时可以换多少调休",
])
def test_plain_language_goes_to_knowledge(gateway,q):
    ask,sent,_=gateway
    assert ask(q)[0]["engine_mode"]=="dify_live"
    assert sent[-1]["query"]==q


def test_private_local_followup_context_is_bound_to_owner(gateway):
    ask,sent,_=gateway
    msg,cid=ask("月基本工资4350元，早退3.5小时扣多少钱？")
    assert "100.00 元" in msg["answer_text"] and not sent
    ask("那我怎么申诉？",cid)
    assert "早退" in sent[-1]["query"] and "4350" not in str(sent)
    ask("那我怎么申诉？",cid,"emp_aftersales")
    assert "早退" not in sent[-1]["query"] and "conversation_id" not in sent[-1]


def test_described_process_does_not_hide_calculation(gateway):
    ask,sent,_=gateway
    result,_=ask("本月漏卡4次，2次走流程补登了，2次没补登，怎么扣款？")
    assert result["engine_mode"]=="policy_rules" and not sent


def test_stale_index_disables_calculation_and_local_links(gateway, monkeypatch):
    ask,sent,client=gateway
    async def changed():
        return {"state":"changed"}
    monkeypatch.setattr(client.app.state.monitor, "status", changed)
    headers = {"Authorization":"Bearer "+client.post("/api/auth/login",json={"mock_user_id":"emp_normal"}).json()["access_token"]}
    resp=client.post("/api/chat/stream",headers=headers,json={"prefer_rules":True,"query":"迟到10分钟扣多少"})
    assert "暂停" in resp.text and "30.00" not in resp.text and not sent
    assert client.get("/api/sources/lookup?q=3.2.2",headers=headers).status_code==503
    result,_=ask("试用期怎么转正")
    assert result["engine_mode"]=="dify_live" and result["citations"]==[]


def test_local_turn_breaks_stale_upstream_context(gateway):
    ask,sent,_=gateway
    _,a=ask("员工体检有什么要求")
    _,b=ask("迟到45分钟扣多少钱",a)
    ask("那怎么申诉",b)
    assert "迟到" in sent[-1]["query"] and "conversation_id" not in sent[-1]


def test_cross_topic_and_sensitive_query(gateway):
    ask,sent,_=gateway
    ask("我底薪4350元，电话13812345678，加班费一直没发怎么办？")
    assert "4350" not in str(sent) and "13812345678" not in str(sent)
    r,_=ask("出差4天谁审批，住宿费上限怎么算？")
    assert "总经理" in r["answer_text"] and "住宿" in sent[-1]["query"]
    ask("我工资是4350元，离职手续怎么办")
    assert "4350" not in str(sent)


def test_approval_catalog_exact_and_ambiguous():
    from gateway.approvals import match_forms
    url="https://aflow.dingtalk.com/dingtalk/mobile/homepage.htm?process=1"
    forms=[{"name":"请假申请单", "url":url},{"name":"加班申请","url":"https://evil.example/x"},
           {"name":"补卡", "url":url},{"name":"补卡申请","url":url+"2"}]
    assert match_forms(forms)=={"oa_leave_general":url}


def test_visible_templates_are_scoped_and_paged(monkeypatch):
    import asyncio
    from gateway.approvals import ApprovalDirectory
    from gateway.auth import AuthUser, DingTalkDirectory
    cfg=GatewaySettings(dingtalk_app_key="demo", dingtalk_app_secret="test", dingtalk_corp_id="company",
                        oa_processes={"leave_half":"a","leave_short":"b","leave_long":"c",
                                      "oa_special_attendance":"d","oa_overtime":"e","oa_business_trip":"f"})
    directory=DingTalkDirectory(cfg)
    async def token(_):
        return "temporary"
    monkeypatch.setattr(directory,"_get_app_access_token",token)
    calls=[]
    def request(req):
        uid=req.url.params["userId"]
        calls.append(uid)
        if uid=="blocked":
            return httpx.Response(403,json={"message":"Workflow.Form.Read"})
        page=int(req.url.params["nextToken"])
        def form(name,code):
            return {"name":name, "processCode":code, "url":"https://aflow.dingtalk.com/dingtalk/mobile/homepage.htm?corpid=company&processCode="+code}
        if not page:
            result={"processList":[form("请假申请1-3天","b"),form("加班申请","wrong")],"nextToken":100}
        else:
            result={"processList":[form("补卡申请（新）","d"),form("请假申请0.5天","a")]}
        return httpx.Response(200,json={"result":result})
    original=httpx.AsyncClient
    monkeypatch.setattr("gateway.approvals.httpx.AsyncClient",lambda **kw:original(transport=httpx.MockTransport(request),**kw))
    catalog=ApprovalDirectory(cfg,directory)
    def read(uid):
        return asyncio.run(catalog.lookup(AuthUser(uid,uid,[],"",auth_source="dingtalk")))
    links,_=read("employee")
    assert set(links)=={"oa_annual_leave","oa_leave_general","oa_special_attendance"}
    assert [v["title"] for v in links["oa_annual_leave"]]==["请假申请0.5天","请假申请1-3天"]
    assert links==read("employee")[0]
    blocked,reason=read("blocked")
    assert blocked=={} and "Workflow.Form.Read" in reason
    assert calls==["employee","employee","blocked"]


def test_sync_refuses_changed_text_and_incomplete_index(tmp_path):
    from gateway.kb_status import compare, fingerprint
    p=tmp_path/"01_手册.md"
    p.write_text("公司作息",encoding="utf-8")
    docs=[dict(name=p.name,status="completed",segments=1,ready=1,digest="x")]
    baseline=fingerprint(tmp_path,docs)
    assert compare(tmp_path,docs,baseline)=="verified"
    assert compare(tmp_path,[dict(docs[0],digest="y")],baseline)=="changed"
    assert compare(tmp_path,[dict(docs[0],ready=0)],baseline)=="indexing"
    p.write_text("制度更新",encoding="utf-8")
    assert compare(tmp_path,docs,baseline)=="changed"

