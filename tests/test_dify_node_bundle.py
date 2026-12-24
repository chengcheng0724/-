"""Tests for the single-file Dify Code Node bundle (deploy/dify_nodes/policy_calc_dify_node.py)."""

from __future__ import annotations

import ast
import importlib.util
import json
from pathlib import Path
import sys


BUNDLE_PATH = (
    Path(__file__).resolve().parents[1]
    / "deploy"
    / "dify_nodes"
    / "policy_calc_dify_node.py"
)


def _load_bundle_module():
    spec = importlib.util.spec_from_file_location("policy_calc_dify_node_standalone", BUNDLE_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_bundle_ast_pure_stdlib_only() -> None:
    """AST check: bundled single file uses Python stdlib imports only and zero relative imports."""
    assert BUNDLE_PATH.exists(), f"Missing generated bundle: {BUNDLE_PATH}"
    tree = ast.parse(BUNDLE_PATH.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".")[0]
                assert top in sys.stdlib_module_names, f"Non-stdlib import: {top!r}"
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "Relative imports are not allowed in Dify single-file Code Node"
            assert node.module is not None
            top = node.module.split(".")[0]
            assert top in sys.stdlib_module_names, f"Non-stdlib import: {top!r}"


def test_bundle_standalone_execution_and_string_schema() -> None:
    """Isolated execution via importlib verifies Dify String output schema & exact results."""
    mod = _load_bundle_module()

    # 1. Attendance Fig. 1 scenario
    att_out = mod.main("attendance", '{"base_salary": 4350, "late_minutes_list": [20, 45, 210]}')
    assert set(att_out.keys()) == {"ok", "summary", "result_json", "has_guardrail", "guardrail_json", "error"}
    assert all(isinstance(v, str) for v in att_out.values())
    assert att_out["ok"] == "true"
    assert att_out["error"] == ""
    assert att_out["has_guardrail"] == "false"
    att_parsed = json.loads(att_out["result_json"])
    assert att_parsed["details"]["total_direct_deduction"] == 180.0
    assert att_parsed["details"]["written_warning_triggered"] is True

    # 2. Annual leave scenario with guardrail
    leave_out = mod.main("leave", '{"leave_type": "年假", "company_tenure_years": 2, "social_work_years": 11}')
    assert all(isinstance(v, str) for v in leave_out.values())
    assert leave_out["ok"] == "true"
    assert leave_out["has_guardrail"] == "true"
    leave_parsed = json.loads(leave_out["result_json"])
    assert leave_parsed["details"]["company_annual_leave_days"] == 3
    assert leave_parsed["details"]["statutory_annual_leave_days"] == 10
    guardrails = json.loads(leave_out["guardrail_json"])
    assert len(guardrails) == 1
    assert guardrails[0]["category"] == "annual_leave_diff"

    # 3. Invalid JSON handling
    bad_json = mod.main("attendance", "{bad")
    assert all(isinstance(v, str) for v in bad_json.values())
    assert bad_json["ok"] == "false"
    assert bad_json["error"]

    # 4. Unknown action handling
    bad_action = mod.main("bad_action", "{}")
    assert all(isinstance(v, str) for v in bad_action.values())
    assert bad_action["ok"] == "false"
    assert bad_action["error"]
