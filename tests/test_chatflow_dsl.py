"""Tests for the V1 Policy Assistant Dify 0.7.0 Chatflow DSL and embedded Code Node."""

from __future__ import annotations

import ast
import json
from pathlib import Path
import sys
import yaml


DSL_PATH = (
    Path(__file__).resolve().parents[1]
    / "deploy"
    / "dify_nodes"
    / "hxl_policy_assistant_chatflow.yml"
)


def _load_dsl() -> dict:
    assert DSL_PATH.exists(), f"Missing generated DSL file: {DSL_PATH}"
    return yaml.safe_load(DSL_PATH.read_text(encoding="utf-8"))


def _exec_embedded_code_node(dsl: dict) -> dict:
    code_nodes = [n for n in dsl["workflow"]["graph"]["nodes"] if n["data"]["type"] == "code"]
    assert len(code_nodes) == 1
    code_src = code_nodes[0]["data"]["code"]
    namespace: dict = {}
    exec(code_src, namespace)
    return namespace


def test_chatflow_dsl_structure_and_wiring() -> None:
    """DSL matches Dify 0.7.0 advanced-chat schema with 6 wired nodes & local dataset/models."""
    dsl = _load_dsl()
    assert dsl["version"] == "0.7.0"
    assert dsl["kind"] == "app"
    assert dsl["app"]["mode"] == "advanced-chat"

    nodes = dsl["workflow"]["graph"]["nodes"]
    edges = dsl["workflow"]["graph"]["edges"]
    assert len(nodes) == 6
    assert len(edges) == 5

    node_types = [n["data"]["type"] for n in nodes]
    assert node_types == ["start", "knowledge-retrieval", "llm", "code", "llm", "answer"]

    edge_links = [(e["source"], e["target"]) for e in edges]
    assert edge_links == [
        ("start", "kr"),
        ("kr", "llm_router"),
        ("llm_router", "code_calc"),
        ("code_calc", "llm_answer"),
        ("llm_answer", "answer"),
    ]

    kr_data = nodes[1]["data"]
    assert kr_data["dataset_ids"] == ["aa7f4f53-3013-4ffd-b098-d0dd257f0842"]
    assert kr_data["multiple_retrieval_config"]["reranking_model"]["model"] == "BAAI/bge-reranker-v2-m3"
    assert nodes[2]["data"]["model"]["name"] == "deepseek-flash"
    assert nodes[4]["data"]["model"]["name"] == "deepseek-flash"
    assert nodes[4]["data"]["context"]["enabled"] is True


def test_embedded_code_node_ast_pure_stdlib() -> None:
    """Embedded Python code inside code_calc uses pure Python stdlib only."""
    dsl = _load_dsl()
    code_src = [n for n in dsl["workflow"]["graph"]["nodes"] if n["data"]["type"] == "code"][0]["data"]["code"]
    tree = ast.parse(code_src)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".")[0]
                assert top in sys.stdlib_module_names, f"Non-stdlib import: {top!r}"
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "Relative imports are forbidden inside Dify Code Node"
            assert node.module is not None
            top = node.module.split(".")[0]
            assert top in sys.stdlib_module_names, f"Non-stdlib import: {top!r}"


def test_embedded_code_node_composite_fig1_and_guardrail_fallback() -> None:
    """Embedded main() executes multi-action Fig. 1 calls and keyword guardrail fallback."""
    dsl = _load_dsl()
    ns = _exec_embedded_code_node(dsl)
    main_fn = ns["main"]

    # 1. Composite Fig. 1 query wrapped in ```json code block
    router_json = (
        "```json\n"
        + json.dumps(
            {
                "intent": "policy_calc",
                "needs_calc": True,
                "calls": [
                    {"action": "attendance", "payload": {"base_salary": 4350, "late_minutes_list": [20, 45, 210]}},
                    {"action": "leave", "payload": {"leave_type": "年假", "company_tenure_years": 2, "social_work_years": 11}},
                ],
            },
            ensure_ascii=False,
        )
        + "\n```"
    )
    out = main_fn(
        "我入职2年，社会工龄11年，今年年假几天？底薪4350迟到20分、45分和3.5小时扣多少？",
        router_json,
    )
    assert all(isinstance(v, str) for v in out.values())
    assert out["calc_used"] == "true"
    assert out["has_guardrail"] == "true"
    assert out["calc_error"] == ""

    results = json.loads(out["calc_result_json"])
    assert len(results) == 2
    assert results[0]["details"]["total_direct_deduction"] == 180.0
    assert results[0]["details"]["written_warning_triggered"] is True
    assert results[1]["details"]["company_annual_leave_days"] == 3
    assert results[1]["details"]["statutory_annual_leave_days"] == 10

    guardrails = json.loads(out["guardrail_json"])
    assert len(guardrails) == 1
    assert guardrails[0]["category"] == "annual_leave_diff"
    assert "1.2" in guardrails[0]["legal_priority_and_statutory_baseline"]

    # 2. Pure Q&A + guardrail fallback when needs_calc=False
    out_qa = main_fn(
        "离职没交接完公司要暂扣工资合法吗？",
        '{"intent":"labor_law_guardrail","needs_calc":false,"calls":[]}',
    )
    assert out_qa["calc_used"] == "false"
    assert out_qa["has_guardrail"] == "true"
    qa_guardrails = json.loads(out_qa["guardrail_json"])
    assert qa_guardrails[0]["category"] == "resignation_wage_withholding"

    # 3. Malformed router output resilience
    out_bad = main_fn("男员工陪产假到底几天？", "not valid json")
    assert all(isinstance(v, str) for v in out_bad.values())
    assert out_bad["calc_used"] == "false"
    assert out_bad["has_guardrail"] == "true"
    bad_guardrails = json.loads(out_bad["guardrail_json"])
    assert bad_guardrails[0]["category"] == "paternity_leave"

    # 4. Composite Test 3: paternity leave + weekend 4h overtime
    out_t3 = main_fn(
        "男员工配偶生产护理假/陪产假有几天？另外周末加班4小时按25元/小时给合法吗？",
        json.dumps(
            {
                "intent": "labor_law_guardrail",
                "needs_calc": True,
                "calls": [
                    {"action": "leave", "payload": {"leave_type": "护理假"}},
                    {"action": "overtime", "payload": {"hours": 4, "overtime_type": "rest_day"}},
                ],
            },
            ensure_ascii=False,
        ),
    )
    assert out_t3["calc_used"] == "true"
    assert out_t3["has_guardrail"] == "true"
    t3_results = json.loads(out_t3["calc_result_json"])
    assert t3_results[0]["details"]["company_entitled_days"] == 7
    assert t3_results[1]["details"]["company_pay"] == 100.0
    t3_cats = {g["category"] for g in json.loads(out_t3["guardrail_json"])}
    assert t3_cats == {"paternity_leave", "overtime_rate"}

    # 5. Partial-argument year_end_bonus call (sick leave > 30d without regularization months)
    out_t2 = main_fn(
        "年终奖的计算公式是什么？正式员工当年病假超过30天会怎样？",
        json.dumps(
            {
                "intent": "policy_calc",
                "needs_calc": True,
                "calls": [
                    {
                        "action": "year_end_bonus",
                        "payload": {"is_formal_employee": True, "annual_sick_leave_days": 31},
                    }
                ],
            },
            ensure_ascii=False,
        ),
    )
    assert out_t2["calc_used"] == "true"
    assert out_t2["calc_error"] == ""
    t2_res = json.loads(out_t2["calc_result_json"])[0]
    assert t2_res["details"]["eligible"] is False


def test_answer_prompt_includes_v1_1_guardrails() -> None:
    """Answer & router prompts include exact clause attribution and anti-jargon constraints."""
    dsl = _load_dsl()
    nodes = dsl["workflow"]["graph"]["nodes"]
    router_sys = nodes[2]["data"]["prompt_template"][0]["text"]
    answer_sys = nodes[4]["data"]["prompt_template"][0]["text"]
    assert "4.2-2.1.3" in answer_sys
    assert "F09" in answer_sys
    assert "4.2-2.4.1" in answer_sys
    assert "therefore" in answer_sys
    assert "核算函数报错" in answer_sys
    assert "overtime" in router_sys and "rest_day" in router_sys


def test_embedded_attendance_without_salary() -> None:
    main_fn = _exec_embedded_code_node(_load_dsl())["main"]
    request = {"needs_calc": True, "calls": [{"action": "attendance", "payload": {"late_minutes_list": [20, 45]}}]}
    result = main_fn("迟到20分钟、45分钟怎么扣", json.dumps(request))
    assert not result["calc_error"]
    details = json.loads(result["calc_result_json"])[0]["details"]
    assert details["total_direct_deduction"] == 80
    assert details["daily_wage"] is None
    request["calls"][0]["payload"]["late_minutes_list"] = [180]
    result = main_fn("迟到180分钟怎么扣", json.dumps(request))
    assert "月基本工资" in result["calc_error"]



def test_embedded_leave_uses_input_over_misrouted_history():
    main = _exec_embedded_code_node(_load_dsl())["main"]
    routed = {"needs_calc": True, "calls": [{"action": "leave", "payload": {"leave_type": "事假", "days": 2.5}}]}
    result = main("我这个月事假请了3.5小时，加上前面已经请过2.5天事假，影响绩效吗？", json.dumps(routed))
    details = json.loads(result["calc_result_json"])[0]["details"]
    assert details["effective_days"] == 1
    assert details["monthly_cumulative_days"] == 3.5
    assert details["perf_deduction_pct"] == 20

def test_latency_profiles_have_explicit_thinking_modes():
    from scripts.build_dify_chatflow_dsl import build_chatflow_dsl_dict
    for profile, expected in [("fast", [False, False]), ("careful", [False, True]), ("baseline", [True, True])]:
        nodes = build_chatflow_dsl_dict(profile)["workflow"]["graph"]["nodes"]
        modes = [n["data"]["model"]["completion_params"]["thinking"] for n in nodes if n["data"]["type"]=="llm"]
        assert modes == expected
