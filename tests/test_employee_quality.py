"""Employee route, traceability and scoring regressions from the live evaluation."""
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from gateway.app import create_app
from gateway.config import GatewaySettings
from gateway.retriever_local import LocalPolicyRetriever
from policy_calc import detect_guardrails_from_text
from scripts import run_v1_eval as runner

DATA = Path(__file__).resolve().parents[1] / "data/eval"
CASES = {v["id"]: v for v in map(json.loads, (DATA / "golden_v1_eval.jsonl").read_text(encoding="utf-8").splitlines())}
KB = LocalPolicyRetriever(GatewaySettings().kb_markdown_path)


def test_commute_needs_accident_context():
    for q in ["上下班时间是什么？", "电动车停在哪", "出差补贴125元吗？", "请事假90天"]:
        assert not detect_guardrails_from_text(q)
    for q in ["上下班路上被撞", "下班途中摔伤", "交通事故算工伤吗"]:
        assert "commute_work_injury" in {g["category"] for g in detect_guardrails_from_text(q)}


def test_subclauses_and_all_eight_sources():
    refs = KB.extract_clause_refs("4.2-2.5.5（4）、4.2-2.5.5(4)，4.2-2.5.5 第（1）项（p.17）")
    assert refs == ["4.2-2.5.5(4)", "4.2-2.5.5(1)"]
    assert not KB.lookup_clauses(KB.extract_clause_refs("4.2-2.5.5(9)"))
    ids = ["5.2.3.4-B", "1.2", "10.1", "5.1.1", "4.2-2.1.1", "4.2-2.1.2", "4.2-2.1.3", "6.2.5.2"]
    assert [r["clause_id"] for r in KB.answer_citations(" ".join(ids), "年假与迟到")] == ids


@pytest.fixture
def ask(tmp_path, monkeypatch):
    cfg = GatewaySettings(db_path=tmp_path/"test.db", dify_general_api_key="test", dify_fallback_on_error=False)
    client = TestClient(create_app(cfg))
    token = client.post("/api/auth/login", json={"mock_user_id": "emp_normal"}).json()["access_token"]

    async def upstream(**kwargs):
        yield "delta", {"text":"模型回答"}
        yield "done_payload", dict(message_id="m", conversation_id="c", answer_text="模型回答", citations=[], oa_cards=[])
    monkeypatch.setattr("gateway.dify_proxy._proxy_dify_streaming", upstream)

    def send(q):
        resp = client.post("/api/chat/stream", headers={"Authorization": f"Bearer {token}"},
                           json={"query": q, "prefer_rules": True})
        result = runner._parse_sse(resp.text)
        assert result["complete"]
        return result
    return send


def test_fast_hours_and_accident_are_separate(ask):
    hours = ask(CASES["G-01"]["query"])
    assert hours["engine_mode"] == "dify_live"
    assert "9:00" not in ask("上下班路上发生交通事故算工伤吗")["answer_text"]


def test_unknown_questions_still_go_online(ask):
    assert ask("会议室预订流程")["engine_mode"] == "dify_live"
    assert ask("客户要求加班时如何安排班车")["engine_mode"] == "dify_live"


@pytest.mark.parametrize("q", [
    "我此前事假2.5天，这次请3个半小时，影响绩效吗",
    "之前请了2.5天事假，现在再请210分钟，一共几天",
    "本月先前有2.5天事假，今天再请3小时30分钟",
    "我上次事假2.5天，本次请3.5小时",
])
def test_previous_leave_is_not_reused_as_current(ask, q):
    answer = ask(q)["answer_text"]
    assert "累计 3.5 天" in answer and "20%" in answer and "确认" in answer


def test_compound_question_retains_each_topic_and_evidence(ask):
    answer = ask(CASES["G-30"]["query"])
    assert "4.2-2.5.5(1)" in {r["clause_id"] for r in answer["citations"]}
    assert "总经理" in answer["answer_text"] and "模型回答" in answer["answer_text"]
    answer = ask("迟到20分钟扣多少钱？另外，北京出差住宿上限多少？")
    assert "30.00 元" in answer["answer_text"] and "模型回答" in answer["answer_text"]


def test_unknown_or_conflicting_amounts_require_clarification(ask):
    text = ask("事假2天或4天怎么算")["answer_text"]
    assert "请补充" in text
    text = ask("本月事假3.5小时，前面2.5天，月累计10天")["answer_text"]
    assert "请补充" in text and "20%" not in text


def test_review_does_not_accept_numeric_suffixes():
    assert hasattr(runner, "assess_answer")
    for key, question in [("G-02","试用期16个月，提前30天交辞职申请书。"),
                          ("G-09","旷工半天，直接扣款合计1100元。"),
                          ("G-09","旷工半天，直接扣款合计100元，另扣50元。")]:
        assert runner.assess_answer(CASES[key], question, [])["facts"]


@pytest.mark.parametrize(("key","answer"), [
    ("G-01","冬季9:00—12:00，13:00—17:30，夏季8:30—12:00，13:30—17:30。"),
    ("G-05","嘉奖200元，执行经理；表彰500元、特别奖500元以上，总经理。"),
    ("G-09","旷工半天，底薪4350元，不叠加50元罚款。直接扣款合计：100.00元。"),
    ("G-25","财务管理制度尚未收录，请咨询财务部。"),
])
def test_review_tolerates_equivalent_expressions(key, answer):
    assert hasattr(runner, "assess_answer")
    result = runner.assess_answer(CASES[key], answer, [])
    assert not result["facts"] and result["sources"]


def test_disjoint_checks_for_guard_structure_and_numbers():
    assert hasattr(runner, "assess_answer")
    answer = ("公司制度（p.28）为10天，法定基准为5天。法律法规优先。按社会累计工作年限，"
              "请与行政人事部核实。")
    result = runner.assess_answer(CASES["G-16"], answer, [])
    assert result["facts"] and not result["guards"]
    assert runner.assess_answer(CASES["G-16"], answer.split("请与")[0], [])["guards"]
    assert runner.assess_answer(CASES["G-01"], "上下班时间以及工伤认定", [])["relevance"]


def test_strict_gate_still_blocks_numerical_false_positives():
    sources = KB.lookup_clauses(CASES["G-02"]["expected_citations"])
    parsed = dict(engine_mode="dify_live", complete=True, citations=sources,
                  answer_text="试用期16个月，提前30天交辞职申请书。")
    assert runner._grade(CASES["G-02"], parsed, "live", KB)[0]


def test_employee_eval_allows_rules_but_not_silent_fallback():
    c = CASES["G-06"]
    p = dict(engine_mode="policy_rules", complete=True, citations=KB.lookup_clauses(c["expected_citations"]),
             answer_text="工龄自动清零，重新入职")
    assert not runner._grade(c, p, "employee", KB)[0]
    p["engine_mode"] = "local_fallback"
    assert runner._grade(c, p, "employee", KB)[0]


def test_common_topics_must_not_swallow_unrelated_requests(ask):
    for q in ["离职后社保怎么转", "上班时间能使用手机吗？", "亲属住院可以请什么假？"]:
        assert ask(q)["engine_mode"] == "dify_live"
    r = ask("迟到20分钟扣多少钱？另外会议室怎么预约？")
    assert "30.00 元" in r["answer_text"] and "模型回答" in r["answer_text"]
    assert "4.2-2.1.1" in {i["clause_id"] for i in r["citations"]}


def test_exact_retrieved_excerpt_must_also_be_quoted_on_correct_page():
    snippet = "配偶生产，员工享受7天护理假"
    evidence = [{"snippet": "[p.26] （6） " + snippet + ";"}]
    answer = "《管理制度汇编》（p.26）写明：" + snippet + "。"
    match = KB.answer_citations(answer, "护理假", evidence)
    assert [r["clause_id"] for r in match] == ["5.2.3.2"]
    assert not KB.answer_citations(answer.replace("7天", "17天"), "护理假", evidence)
    assert not KB.answer_citations(answer.replace("26", "25"), "护理假", evidence)


def test_repeated_heading_does_not_swap_leave_baselines():
    text = "公司制度口径与法定基准口径不同，分别为：公司制度口径：5天。法定基准口径：10天。按社会累计工作年限，问行政人事部。"
    result = runner.assess_answer(CASES["G-16"], text, [])
    assert not result["facts"]


def test_total_is_not_an_application_or_approval_request(ask):
    text = ask("事假这个月已经累计10天，绩效如何？")["answer_text"]
    assert "当月无绩效及提成" in text and "总经理审批" not in text
    assert "20%" not in text and "书面警告" in text
    text = ask("之前请了2.5天事假，这次还要请假，影响绩效吗")["answer_text"]
    assert "请补充" in text


def test_leave_amount_and_confirmation_are_separate(ask):
    r = ask(CASES["G-11"]["query"])
    assert "**当月累计 3.5 天**" in r["answer_text"] and ">=" not in r["answer_text"]
    assert "4.2-3.1.2" not in [c["clause_id"] for c in r["citations"]]
    r = ask("上个月有事假2.5天，这次请3.5小时，影响绩效吗")
    assert "20%" not in r["answer_text"]


def test_scheduled_hours_never_claim_holiday_dates(ask):
    assert ask("春节上班时间是什么？")["engine_mode"] == "dify_live"
    assert ask("周六上班时间是什么？")["engine_mode"] == "dify_live"


def test_production_validation_is_offline_and_does_not_open_staff_store(tmp_path):
    from scripts import check_production
    cfg = GatewaySettings(db_path=tmp_path/"real.db", auth_mode="dingtalk", dingtalk_corp_id="c",
                          dingtalk_app_key="application", dingtalk_app_secret="test-credential",
                          dingtalk_agent_id="id", dify_general_api_key="test-key")
    assert not check_production.validate(cfg)["ready"]
    cfg.session_secret = "a" * 40
    cfg.admin_user_ids = ("staff-id",)
    report = check_production.validate(cfg)
    assert report["ready"] and not cfg.db_path.exists()
    assert "staff-id" not in str(report) and "test-key" not in str(report)


def test_reverse_order_and_same_topic_questions_keep_both_parts(ask):
    for q in ["会议室怎么预约？另外迟到20分钟扣多少钱？", "迟到20分钟扣多少钱？会议室怎么预约？"]:
        text = ask(q)["answer_text"]
        assert "30.00 元" in text and "模型回答" in text
    text = ask("迟到20分钟怎么扣？另外早退45分钟怎么扣？")["answer_text"]
    assert "30.00 元" in text and "50.00 元" in text


def test_currency_and_durations_never_become_source_cards():
    assert not KB.answer_citations("总额 100.00 元，旷工 1.2 天，出勤 3.5 天。", "试算")
    assert [r["clause_id"] for r in KB.answer_citations("依据 1.2 （p.3）","制度")] == ["1.2"]


def test_explicit_work_hours_preserve_context_in_compound_question(ask):
    r = ask("公司上下班时间是几点？另外我本月事假2.5天，再请3.5小时会怎样？")
    assert "模型回答" in r["answer_text"] and "累计 3.5 天" in r["answer_text"]


def test_stream_reports_only_numeric_node_timings(tmp_path, monkeypatch):
    import httpx

    def respond(request):
        events = [
            {"event":"node_finished", "data":{"node_id":"kr", "elapsed_time":0.2, "outputs":"PRIVATE_FIXTURE"}},
            {"event":"node_finished", "data":{"node_id":"llm_router", "elapsed_time":1.8}},
            {"event":"node_finished", "data":{"node_id":"unknown", "elapsed_time":9}},
            {"event":"node_finished", "data":{"node_id":"code_calc", "elapsed_time":"not_a_time"}},
            {"event":"message", "answer":"收到"},
            {"event":"node_finished", "data":{"node_id":"llm_answer", "elapsed_time":4.1}},
            {"event":"message_end"},
        ]
        return httpx.Response(200, text="".join("data: "+json.dumps(e)+"\n\n" for e in events))

    cfg = GatewaySettings(db_path=tmp_path/"test.db", dify_general_api_key="test")
    client = TestClient(create_app(cfg))
    token = client.post("/api/auth/login", json={"mock_user_id":"emp_normal"}).json()["access_token"]
    orig = httpx.AsyncClient
    monkeypatch.setattr("gateway.dify_proxy.httpx.AsyncClient", lambda **kw: orig(transport=httpx.MockTransport(respond), **kw))
    resp = client.post("/api/chat/stream", json={"query":"会议室预约"}, headers={"Authorization":f"Bearer {token}"})
    assert "PRIVATE_FIXTURE" not in resp.text
    parsed = runner._parse_sse(resp.text)
    assert parsed.get("stages_ms") == {"retrieval":200,"routing":1800,"generation":4100}

