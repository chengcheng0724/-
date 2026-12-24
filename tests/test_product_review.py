"""Regression cases for questions, real stream scoring, staff-only tools and the operations queue."""
import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from gateway.app import create_app
from gateway.config import GatewaySettings
from gateway.dify_proxy import build_local_fallback_answer
from gateway.retriever_local import LocalPolicyRetriever
from scripts.run_v1_eval import _grade, _matches_details, _parse_sse, _run_eval


@pytest.fixture(scope="module")
def retriever():
    return LocalPolicyRetriever(GatewaySettings().kb_markdown_path)


@pytest.mark.parametrize(("question", "expected"), [
    ("月薪4350元，旷工1天扣多少钱", "200.00 元"),
    ("月薪4350元，迟到20分钟，另有旷工1天扣多少钱", "230.00 元"),
    ("迟到一次20分钟，一次45分钟", "80.00 元"),
    ("早退四十五分钟", "50.00 元"),
    ("迟到两个半小时", "50.00 元"),
    ("我入职2年，社会累计工作11年，年假几天", "社会累计工龄 11 年"),
    ("本月迟到两次，每次20分钟", "60.00 元"),
    ("早退了3次，每次31分钟", "150.00 元"),
    ("迟到2次共40分钟", "请确认"),
    ("漏卡四次，已补登两次", "30.00 元"),
    ("漏卡4次，未补登2次", "30.00 元"),
    ("漏卡4次未补登", "90.00 元"),
    ("本月漏卡3次怎么扣", "已补登次数"),
    ("漏卡3次，已补登4次", "不符"),
    ("之前已请事假2.5天，这次请3.5小时", "当月累计 3.5 天"),
    ("在公司干了3年，社会工龄已经12年了，年假几天", "本司工龄 3 年"),
    ("这次我去上海出差住宿费用多少？", "财务部"),
    ("这次表彰的奖金谁批准", "总经理"),
])
def test_employee_questions(retriever, question, expected):
    text, _, _ = build_local_fallback_answer(question, "general_policy", retriever)
    assert expected in text


def test_no_irrelevant_oa_or_engineering_labels(retriever):
    for q in ["公司上下班时间表", "设备故障代码 E04", "年终奖具体公式", "我辞职需提前多久", "4350元"]:
        answer, refs, cards = build_local_fallback_answer(q, "general_policy", retriever)
        assert not cards, (q, cards)
    _, refs, _ = build_local_fallback_answer("接电话应该报什么公司名", "general_policy", retriever)
    assert refs and "F09" not in str(refs)


def login(client, uid):
    r = client.post("/api/auth/login", json={"mock_user_id": uid})
    return {"Authorization": "Bearer " + r.json()["access_token"]}


def test_missing_live_key_never_overwrites_report(tmp_path, monkeypatch):
    monkeypatch.setenv("DIFY_GENERAL_API_KEY", "")
    report = tmp_path / "live.md"
    with pytest.raises(SystemExit, match="DIFY_GENERAL_API_KEY"):
        _run_eval("live", report)
    assert not report.exists()


def test_evaluator_negative_controls(retriever):
    path = Path(__file__).parents[1] / "data/eval/golden_v1_eval.jsonl"
    wrong = {"complete": True, "engine_mode": "local_fallback", "answer_text": "午餐请带好餐具。",
             "citations": [{"clause_id": "0", "page": "p.0"}]}
    for case in map(json.loads, path.read_text(encoding="utf-8").splitlines()):
        assert _grade(case, wrong, "local", retriever)[0]
    assert not _matches_details({"ok": True, "result": {}}, {"company_pay": 100})
    assert not _matches_details({"ok": True, "result": {"details": {"company_pay": 99}}}, {"company_pay": 100})
    raw = 'event: meta\ndata: {"engine_mode":"dify_live"}\n\nevent: delta\ndata: {"text":"partial"}\n\n'
    assert not _parse_sse(raw)["complete"]
    assert not _parse_sse(raw + "event: error\ndata: {}\n\n")["complete"]


def test_separate_topics_and_documents(tmp_path):
    cfg = GatewaySettings(db_path=tmp_path/"a.db", dify_general_api_key="duplicate", dify_aftersales_api_key="duplicate")
    assert not cfg.dify_key_for_topic("aftersales_tech")
    client = TestClient(create_app(cfg))
    normal, tech = login(client,"emp_normal"), login(client,"emp_aftersales")
    params = {"title":"售后现场故障处理摘要","text":"示例"}
    assert client.post("/api/tools/document",headers=normal,json=params).status_code == 403
    assert client.post("/api/tools/document",headers=tech,json=params).status_code == 200
    payload = {"topic_id":"aftersales_tech","query":"现场设备报警"}
    r = client.post("/api/chat/stream",headers=tech,json=payload)
    out = _parse_sse(r.text)
    assert out["complete"] and not out["citations"] and "aftersales_tech" not in out["answer_text"]
    assert client.app.state.storage.get_query_insights()["by_hit_status"]["unavailable"] == 1


def test_retrieval_metadata_is_not_replaced_by_policy(tmp_path, monkeypatch):
    cfg = GatewaySettings(db_path=tmp_path/"a.db", dify_aftersales_api_key="mock", dify_base_url="https://mock.invalid/v1")
    client = TestClient(create_app(cfg))
    resources = [{"document_name":"设备手册.pdf","content":"样例","page":8,"internal_id":"hidden-id"}]
    def respond(request):
        frames = [{"event":"message","answer":"参见手册"}, {"event":"message_end","metadata":{"retriever_resources":resources}}]
        return httpx.Response(200, text="".join("data: "+json.dumps(f)+"\n\n" for f in frames))
    original = httpx.AsyncClient
    monkeypatch.setattr("gateway.dify_proxy.httpx.AsyncClient",lambda **kw: original(transport=httpx.MockTransport(respond),**kw))
    tech = login(client,"emp_aftersales")
    def refs():
        r = client.post("/api/chat/stream",headers=tech,json={"topic_id":"aftersales_tech","query":"设备出差维修"})
        assert "hidden-id" not in r.text and "管理制度汇编" not in r.text
        return _parse_sse(r.text)["citations"]
    assert refs()[0]["source_doc"] == "设备手册.pdf"
    resources.clear()
    assert refs() == []


def test_queue_and_insights(tmp_path):
    client = TestClient(create_app(GatewaySettings(db_path=tmp_path/"a.db")))
    s = client.app.state.storage
    kwargs = dict(user_id="emp_normal", user_name="甲", departments=["测试"], topic_id="general_policy")
    for n in range(101):
        s.create_feedback(**kwargs, message_id=str(n), rating="accurate" if n else "error", query="底薪4350元", answer_excerpt="试算")
    admin=login(client,"dev_admin")
    result = client.get("/api/admin/feedback?status=open",headers=admin).json()
    assert len(result["items"]) == 1 and "4350" not in str(result)
    assert len(client.get("/api/admin/feedback?offset=100",headers=admin).json()["items"]) == 1
    for status in ("miss","hit",""):
        s.record_audit(**kwargs,action="chat_query" if status else "chat_error",status_code=200,
                       query="月基本工资4350元" if status else "旧记录",hit_status=status)
    data = s.get_query_insights(days=7)
    assert "4350" not in str(data)
    assert data["top_queries"][0]["last_hit_status"] == "hit"
    assert data["by_hit_status"]["error"] == 1
    assert data["trend"][-1]["queries"] == 3
    assert s.get_query_insights(days=7,topic="aftersales_tech")["total_queries"] == 0


def test_bookmarks_scoped_to_account(tmp_path):
    client = TestClient(create_app(GatewaySettings(db_path=tmp_path/"a.db")))
    normal, tech = login(client,"emp_normal"), login(client,"emp_aftersales")
    item = {"refs":["5.1.1"],"saved":True}
    assert client.put("/api/bookmarks",headers=normal,json=item).status_code == 200
    assert client.get("/api/bookmarks",headers=tech).json()["items"] == []
    assert client.get("/api/bookmarks",headers=normal).json()["items"][0]["refs"] == item["refs"]
    assert client.put("/api/bookmarks",headers=normal,json={"refs":["底薪4350元"],"saved":True}).status_code == 422
    client.put("/api/bookmarks",headers=normal,json={**item,"saved":False})
    assert not client.get("/api/bookmarks",headers=normal).json()["items"]


def test_production_rejects_dev_auth(tmp_path):
    with pytest.raises(ValueError,match="钉钉"):
        create_app(GatewaySettings(production=True,db_path=tmp_path/"not-created.db"))


def test_general_policy_prefers_canonical_handbook_citations_over_dify_resources(tmp_path, monkeypatch):
    cfg = GatewaySettings(
        db_path=tmp_path / "a.db",
        dify_general_api_key="gen-key",
        dify_base_url="https://mock.invalid/v1",
    )
    client = TestClient(create_app(cfg))
    resources = [{"document_name": "01_武汉华兴隆管理制度汇编_V1清洗版.md", "content": "分段摘录"}]

    def respond(request):
        frames = [
            {"event": "message", "answer": "依据 5.2.3.4 条规定，满 1 年享 3 天年假。"},
            {"event": "message_end", "metadata": {"retriever_resources": resources}},
        ]
        return httpx.Response(200, text="".join("data: " + json.dumps(f) + "\n\n" for f in frames))

    original = httpx.AsyncClient
    monkeypatch.setattr(
        "gateway.dify_proxy.httpx.AsyncClient",
        lambda **kw: original(transport=httpx.MockTransport(respond), **kw),
    )
    headers = login(client, "emp_normal")
    reply = client.post(
        "/api/chat/stream",
        headers=headers,
        json={"topic_id": "general_policy", "query": "年假几天"},
    )
    cits = _parse_sse(reply.text)["citations"]
    assert any(c["clause_id"] == "5.2.3.4-B" and c["page"] == "p.28" for c in cits)
    assert client.put(
        "/api/bookmarks",
        headers=headers,
        json={"refs": [c["clause_id"] for c in cits], "saved": True},
    ).status_code == 200


def test_dify_proxy_strips_split_think_reasoning_blocks(tmp_path, monkeypatch):
    cfg = GatewaySettings(
        db_path=tmp_path / "a.db",
        dify_general_api_key="gen-key",
        dify_base_url="https://mock.invalid/v1",
    )
    client = TestClient(create_app(cfg))
    parts = [
        "<th",
        "ink><!--dify-deepseek-reasoning-->内部自检 严禁暴露 F09</thi",
        "nk>\n\n",
        "依据 4.2-2.5.2 条填写特殊考勤说明。",
    ]

    def respond(request):
        frames = [{"event": "message", "answer": p} for p in parts]
        frames.append({"event": "message_end", "metadata": {}})
        return httpx.Response(200, text="".join("data: " + json.dumps(f) + "\n\n" for f in frames))

    original = httpx.AsyncClient
    monkeypatch.setattr(
        "gateway.dify_proxy.httpx.AsyncClient",
        lambda **kw: original(transport=httpx.MockTransport(respond), **kw),
    )
    headers = login(client, "emp_normal")
    reply = client.post(
        "/api/chat/stream",
        headers=headers,
        json={"topic_id": "general_policy", "query": "忘记打卡怎么补卡"},
    )
    out = _parse_sse(reply.text)
    assert out["complete"] is True
    assert out["answer_text"] == "依据 4.2-2.5.2 条填写特殊考勤说明。"
    for forbidden in ("<think>", "reasoning", "F09"):
        assert forbidden not in reply.text
        assert forbidden not in out["answer_text"]
    assert any(c["clause_id"] == "4.2-2.5.2" and c["page"] == "p.17" for c in out["citations"])


