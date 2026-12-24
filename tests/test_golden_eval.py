"""Validation tests for F09/F02 stakeholder docs and the 30-case Golden V1 eval dataset."""

from __future__ import annotations

import json
from pathlib import Path

from policy_calc import GUARDRAIL_REGISTRY, detect_guardrails_from_text, dify_main


ROOT = Path(__file__).resolve().parents[1]
HR_DOC = ROOT / "docs" / "F09_行政人事部_制度模糊口径确认单.md"
DT_DOC = ROOT / "docs" / "F02_钉钉管理员与售后部门沟通清单.md"
EVAL_JSONL = ROOT / "data" / "eval" / "golden_v1_eval.jsonl"


def _load_eval_cases() -> list[dict]:
    lines = [ln.strip() for ln in EVAL_JSONL.read_text(encoding="utf-8").splitlines() if ln.strip()]
    return [json.loads(ln) for ln in lines]


def test_stakeholder_coordination_docs_clean_and_complete() -> None:
    """F09 HR form and F02 DingTalk/V2 checklist cover required items without internal leakage."""
    for path in (HR_DOC, DT_DOC):
        assert path.exists(), f"Missing stakeholder doc: {path}"
        assert path.stat().st_size > 1000

    hr_text = HR_DOC.read_text(encoding="utf-8")
    for token in ("冬夏令时", "旷工扣薪", "漏卡", "出差审批", "申诉期限", "加倍罚款", "兴明华商贸", "当年度薪酬制度", "财务管理制度", "员工岗位职责"):
        assert token in hr_text, f"Missing HR form item: {token!r}"

    dt_text = DT_DOC.read_text(encoding="utf-8")
    for token in ("CorpId", "AgentId", "AppKey", "AppSecret", "免登", "通讯录只读", "02_售后与工程技术资料", "两档数据隔离"):
        assert token in dt_text, f"Missing DingTalk/V2 doc item: {token!r}"

    forbidden_external_phrases = ("预算", "ROI", "Python 基础", "学习曲线", "F09", "F02", "M1-01")
    for doc_name, text in ((HR_DOC.name, hr_text), (DT_DOC.name, dt_text)):
        for bad in forbidden_external_phrases:
            assert bad not in text, f"Forbidden internal/budget phrase {bad!r} leaked into {doc_name}"


def test_golden_eval_30_cases_structure_and_coverage() -> None:
    """Golden JSONL has 30 sequential cases G-01~G-30 covering all 5 categories & 8 guardrails."""
    assert EVAL_JSONL.exists()
    cases = _load_eval_cases()
    assert len(cases) == 30

    ids = [c["id"] for c in cases]
    assert ids == [f"G-{i:02d}" for i in range(1, 31)]

    required_keys = {
        "id",
        "category",
        "query",
        "expected_citations",
        "must_include",
        "must_not_include",
        "expected_guardrail_categories",
        "calc_calls",
    }
    for c in cases:
        assert required_keys.issubset(c.keys()), f"Missing keys in {c['id']}"
        assert c["query"].strip()
        assert isinstance(c["must_include"], list) and len(c["must_include"]) >= 1

    categories = {c["category"] for c in cases}
    assert categories == {
        "policy_qa",
        "policy_calc",
        "labor_law_guardrail",
        "external_unindexed",
        "ambiguity_and_redline",
    }

    covered_guardrails: set[str] = set()
    for c in cases:
        covered_guardrails.update(c["expected_guardrail_categories"])
    assert covered_guardrails == set(GUARDRAIL_REGISTRY.keys())


def test_golden_eval_deterministic_execution_and_guardrail_detection() -> None:
    """Every calc_calls and expected_guardrail_categories in G-01~G-30 passes policy_calc."""
    cases = _load_eval_cases()
    for c in cases:
        found_guardrails = {g["category"] for g in detect_guardrails_from_text(c["query"])}
        for call in c["calc_calls"]:
            params = {"action": call["action"], **(call.get("payload") or {})}
            out = dify_main(params)
            assert out["ok"] is True, f"{c['id']} calc_call failed: {out}"
            for g in out["result"].get("guardrails", []):
                found_guardrails.add(g["category"])

        expected_g = set(c["expected_guardrail_categories"])
        assert expected_g.issubset(found_guardrails), (
            f"{c['id']} missed expected guardrails: expected={expected_g}, got={found_guardrails}"
        )
