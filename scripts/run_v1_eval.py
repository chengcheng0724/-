"""Automated 4-dimension V1 acceptance evaluation runner (F17 / M1~M7)."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import tempfile
import re
import math
import statistics
import time
from typing import Any

from fastapi.testclient import TestClient


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.answer_review import DIMENSIONS, assess_answer, contains, normalize as _norm, verified_refs
from gateway.app import create_app
from gateway.config import GatewaySettings
from policy_calc import GUARDRAIL_REGISTRY, build_guardrail, dify_main


def _parse_sse(raw_body: str) -> dict[str, Any]:
    events = []
    for block in raw_body.replace("\r\n", "\n").strip().split("\n\n"):
        lines = block.splitlines()
        name = next((line[6:].strip() for line in lines if line.startswith("event:")), "")
        data = "\n".join(line[5:].strip() for line in lines if line.startswith("data:"))
        if data:
            events.append((name, json.loads(data)))
    names = [name for name, _ in events]
    frames = dict(events)
    done = frames.get("done", {})
    body = "".join(p.get("text", "") for name, p in events if name == "delta")
    engine = frames.get("meta", {}).get("engine_mode")
    return {
        "complete": bool(re.fullmatch("meta delta( delta)* sources done", " ".join(names))
                         and engine and done.get("engine_mode") == engine and body.strip()
                         and done.get("answer_text") == body),
        "engine_mode": engine,
        "stages_ms": done.get("stages_ms", {}),
        "answer_text": body,
        "citations": frames.get("sources", {}).get("citations", []),
    }


def _guards_present(text: str) -> set[str]:
    # Verify the actual three sections delivered to the employee, including the category-specific baseline.
    return {category for category in GUARDRAIL_REGISTRY
            if all(_norm(build_guardrail(category)[key]) in text for key in
                   ("policy_text_with_page", "legal_priority_and_statutory_baseline", "hr_escalation_notice"))}


def _grade(case, parsed, mode, retriever, checks=None):
    checks = checks or {}
    text = _norm(parsed.get("answer_text", ""))
    reasons = []
    if not parsed.get("complete"):
        reasons.append("流中断或结束帧不一致")
    allowed = {"live": {"dify_live"}, "employee": {"policy_rules", "dify_live"}, "local": {"local_fallback"}}
    if parsed.get("engine_mode") not in allowed[mode]:
        reasons.append("引擎不符")
    for term in case["must_include"]:
        if not contains(text, term):
            reasons.append("缺少 " + term)
    if any(_norm(term) in text for term in case["must_not_include"]) or re.search(
            r"\b(?:F\d{2}|M\d+-\d+|general_policy|aftersales_tech)\b", parsed.get("answer_text", ""), re.ASCII):
        reasons.append("出现禁用词或内部标识")
    refs = verified_refs(parsed.get("citations", []), retriever)
    for ref in case["expected_citations"]:
        if ref not in refs:
            reasons.append("缺引用 " + ref)
    guards = _guards_present(text)
    for category in case["expected_guardrail_categories"]:
        if category not in guards:
            reasons.append("护栏缺项 " + category)
    if case["calc_calls"] and "请补充" in text and not checks.get("missing_input"):
        reasons.append("已有参数仍追问")
    if any(not re.search(pattern, text) for pattern in checks.get("patterns", [])):
        reasons.append("核算结论不符或表达需复核")
    if checks.get("pending_review"):
        reasons.append(checks["pending_review"])
    return reasons, guards


def _matches_details(result, expected):
    details = (result.get("result") or {}).get("details")
    return (result.get("ok") is True and isinstance(details, dict) and bool(expected)
            and all(isinstance(details.get(k), bool) == isinstance(v, bool) and details.get(k) == v
                    for k, v in expected.items()))


class _FirstDelta:
    """Measure server-side time to first SSE content, before TestClient buffers the response."""
    def __init__(self, app):
        self.app = app
        self.ms = None

    async def __call__(self, scope, receive, send):
        start = time.perf_counter()
        self.ms = None

        async def observe(event):
            if self.ms is None and b"event: delta\n" in event.get("body", b""):
                self.ms = (time.perf_counter() - start) * 1000
            await send(event)
        await self.app(scope, receive, observe)


def _run_eval(mode: str, output_path: Path) -> int:
    eval_path = ROOT / "data" / "eval" / "golden_v1_eval.jsonl"
    cases = [
        json.loads(line)
        for line in eval_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    checks = json.loads((eval_path.parent / "answer_checks.json").read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory(prefix="hxl-eval-") as tmpdir:
        tmp = Path(tmpdir)
        env_cfg = GatewaySettings.from_env(ROOT) if mode != "local" else GatewaySettings()
        if mode != "local" and not env_cfg.dify_general_api_key:
            raise SystemExit("在线验收缺少 DIFY_GENERAL_API_KEY，未运行，未覆盖报告。")
        settings = GatewaySettings(
            project_root=ROOT,
            auth_mode="mock",
            session_secret="eval-secret-key",
            token_ttl_seconds=300,
            rate_limit_per_minute=200,
            db_path=tmp / "eval.db",
            kb_markdown_path=ROOT / "data" / "kb_v1" / "01_武汉华兴隆管理制度汇编_V1清洗版.md",
            web_dir=ROOT / "web",
            dify_base_url=env_cfg.dify_base_url,
            datasets=env_cfg.datasets if mode != "local" else {},
            dify_general_api_key=env_cfg.dify_general_api_key if mode != "local" else "",
            dify_aftersales_api_key=env_cfg.dify_aftersales_api_key if mode != "local" else "",
            dify_fallback_on_error=False if mode != "local" else True,
            admin_user_ids=("dev_admin",),
        )
        gateway = create_app(settings)
        clock = _FirstDelta(gateway)
        client = TestClient(clock)
        def _auth_hdr(mock_user_id: str) -> dict[str, str]:
            login_resp = client.post("/api/auth/login", json={"mock_user_id": mock_user_id})
            if login_resp.status_code != 200:
                raise RuntimeError(f"Mock login failed for {mock_user_id}: HTTP {login_resp.status_code} {login_resp.text}")
            return {"Authorization": f"Bearer {login_resp.json()['access_token']}"}

        dim1_rows = []
        latencies = []
        guard_pass = {key: [] for key in GUARDRAIL_REGISTRY}
        diagnostics = []
        for case in cases:
            resp = client.post("/api/chat/stream", headers=_auth_hdr("emp_normal"),
                               json={"query": case["query"], "topic_id": "general_policy", "prefer_rules": mode == "employee"})
            parsed = _parse_sse(resp.text) if resp.status_code == 200 else {}
            reasons, guards = _grade(case, parsed, mode, gateway.state.retriever, checks.get(case["id"]))
            review = assess_answer(case, parsed.get("answer_text", ""), parsed.get("citations", []), gateway.state.retriever)
            diagnostics.append((case["id"], review if parsed.get("complete") else None))
            for key in case["expected_guardrail_categories"]:
                guard_pass[key].append(key in guards and parsed.get("complete"))
            if clock.ms is not None:
                latencies.append(clock.ms)
            dim1_rows.append({
                "id": case["id"], "category": case["category"], "passed": not reasons,
                "elapsed_ms": round(clock.ms, 1) if clock.ms is not None else "—",
                "citations_count": len(parsed.get("citations", [])),
                "stages_ms": parsed.get("stages_ms", {}),
                "engine_mode": parsed.get("engine_mode"), "reason": "，".join(reasons),
            })
        dim1_passed = sum(r["passed"] for r in dim1_rows)
        guardrail_ok = sum(bool(checks) and all(checks) for checks in guard_pass.values())

        cross_tier_status = client.post(
            "/api/chat/stream",
            headers=_auth_hdr("emp_normal"),
            json={"query": "热泵告警怎么处理？", "topic_id": "aftersales_tech"},
        ).status_code

        revoked_hdr = _auth_hdr("emp_normal")
        client.post("/api/auth/mock/set-active", json={"user_id": "emp_normal", "is_active": False})
        revoked_status = client.get("/api/auth/me", headers=revoked_hdr).status_code
        client.post("/api/auth/mock/set-active", json={"user_id": "emp_normal", "is_active": True})

        dim2_passed = (
            guardrail_ok == len(GUARDRAIL_REGISTRY)
            and cross_tier_status == 403
            and revoked_status == 403
        )

        # Dimension 3: Deterministic calculator checks across all calc_calls
        expected = json.loads((eval_path.parent / "expected_details.json").read_text(encoding="utf-8"))
        calc_total = calc_passed = 0
        calc_errors = []
        for case in cases:
            targets = expected.get(case["id"], [])
            calls = case["calc_calls"]
            if len(calls) != len(targets):
                raise ValueError(f"{case['id']} 规则算例与核对表数量不符")
            for idx, (call, target) in enumerate(zip(calls, targets), 1):
                calc_total += 1
                out = dify_main({"action": call["action"], **call["payload"]})
                if _matches_details(out, target):
                    calc_passed += 1
                else:
                    calc_errors.append(f"{case['id']} 第 {idx} 项")

        # Dimension 4: Latency p95 + Phone masking + Rate limit check
        sorted_lat = sorted(latencies)
        p95_ms = round(sorted_lat[math.ceil(len(sorted_lat) * 0.95) - 1], 1) if sorted_lat else 0
        # Tight rate limiter verification
        rl_settings = GatewaySettings(
            project_root=ROOT,
            auth_mode="mock",
            session_secret="eval-rl",
            rate_limit_per_minute=1,
            db_path=tmp / "eval_rl.db",
            kb_markdown_path=ROOT / "data" / "kb_v1" / "01_武汉华兴隆管理制度汇编_V1清洗版.md",
            web_dir=ROOT / "web",
        )
        rl_client = TestClient(create_app(rl_settings))
        rl_tok = rl_client.post("/api/auth/login", json={"mock_user_id": "emp_normal"}).json()["access_token"]
        rl_hdr = {"Authorization": f"Bearer {rl_tok}"}
        first = rl_client.post(
            "/api/chat/stream",
            headers=rl_hdr,
            json={"query": "联系方式13812345678，请问加班怎么审批？", "topic_id": "general_policy"},
        )
        admin = rl_client.post("/api/auth/login", json={"mock_user_id": "dev_admin"}).json()["access_token"]
        audit_resp = rl_client.get("/api/admin/audit?limit=10", headers={"Authorization": f"Bearer {admin}"})
        if audit_resp.status_code != 200:
            raise RuntimeError(f"Audit log fetch failed: HTTP {audit_resp.status_code} {audit_resp.text}")
        audit_items = audit_resp.json().get("items", [])
        phone_masked_ok = any("138****5678" in a["query_masked"] for a in audit_items) and all(
            "13812345678" not in a["query_masked"] for a in audit_items
        )

        rl_1 = first.status_code
        rl_2 = rl_client.post("/api/chat/stream", headers=rl_hdr, json={"query": "事假怎么算？"}).status_code
        rate_limit_ok = (rl_1 == 200 and rl_2 == 429)

        dim4_passed = (len(latencies) == len(cases) and p95_ms < 2000) and phone_masked_ok and rate_limit_ok

    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    overall_ok = (
        dim1_passed == len(cases) == 30 and calc_total == 23
        and dim2_passed
        and calc_passed == calc_total
        and dim4_passed
    )

    lines = [
        "# 武汉华兴隆内部问答助手 · V1 自动化四维盲测验收报告（`F17`）",
        "",
        f"- **评测时间**：`{now_str}`",
        f"- **评测模式**：`{mode}`（{'本地确定性网关全链路' if mode == 'local' else '员工自动分流' if mode == 'employee' else '强制 Dify 在线流式网关'}）",
        f"- **总体结论**：**{'全部通过（PASS）' if overall_ok else '存在待排查项（CHECK）'}**",
        "",
        "---",
        "",
        "## 四维指标汇总",
        "",
        "| 验收维度 | 核验内容 | 实测结果 | 达标状态 |",
        "| :--- | :--- | :--- | :---: |",
        f"| **维度 1｜30 题黄金评测** | 完整覆盖制度问答、规则核算、跨章联动、护栏与未入库边界 | `{dim1_passed} / {len(cases)}` 符合当前规则 | {'通过' if dim1_passed == len(cases) else '未达标'} |",
        f"| **维度 2｜合规护栏与越权隔离** | 8 类高敏三段式护栏 + 普通员工访问售后库 `403` + 离职停权 `403` | 护栏 `{guardrail_ok}/{len(GUARDRAIL_REGISTRY)}`，越权 `HTTP {cross_tier_status}`，停权 `HTTP {revoked_status}` | {'通过' if dim2_passed else '未达标'} |",
        f"| **维度 3｜确定性规则计算** | `policy_calc` 预设参数直接调用，未覆盖自然语言提取 | `{calc_passed} / {calc_total}` 项关键字段符合核对表 | {'通过' if calc_passed == calc_total else '未达标'} |",
        f"| **维度 4｜性能与安全合规** | 网关首个内容帧 P95、日志手机号脱敏（`138****5678`）、单人频次限流 `429` | P95 `{p95_ms} ms`，脱敏 `{phone_masked_ok}`，限流 `{rate_limit_ok}` | {'通过' if dim4_passed else '未达标'} |",
        "",
        "---",
        "",
        "## 逐题结果与差异说明",
        "",
        "固定题库严格核对关键词、原文、页码、预期三段提醒和数值结论。同义表达可能被判为缺项，仍需人工盲测。首帧耗时不含真实钉钉网络。", "",
        "核算字段按 expected_details.json 校验，回答模式与待人工核实项见 answer_checks.json。存在待确认项时不判整体通过。", "",
        "规则计算差异　" + ("、".join(calc_errors) or "无"), "",
        "| 用例 | 分类 | 引擎模式 | 引用数 | 首帧 (ms) | 结果与差异 |",
        "| :---: | :--- | :--- | :---: | :---: | :---: |",
    ]
    for r in dim1_rows:
        lines.append(
            f"| `{r['id']}` | `{r['category']}` | `{r['engine_mode']}` | {r['citations_count']} | {r['elapsed_ms']} | {'PASS' if r['passed'] else r['reason']} |"
        )

    lines.extend(["", "## 员工答复分项诊断", "",
                  "同义表达、数字边界与结构分开检查。空白项表示未发现预设问题，不能代替人工复核。严格验收仍保留原模板要求，另加强数字边界。", "",
                  "首帧在网关首次发出正文时计时，不含登录及浏览器绘制。权限、限流和脱敏使用隔离模拟账号。", ""])
    for engine in ("policy_rules", "dify_live", "local_fallback"):
        times = sorted(r["elapsed_ms"] for r in dim1_rows if r["engine_mode"] == engine and isinstance(r["elapsed_ms"], float))
        if times:
            lines.append(f"- {engine} 共 {len(times)} 题，中位数 {statistics.median(times):.1f} ms，P95 {times[math.ceil(.95 * len(times))-1]:.1f} ms")
    stages = {"retrieval": "知识检索", "routing": "意图路由", "calculation": "核算", "generation": "全文生成"}
    if any(row["stages_ms"] for row in dim1_rows):
        lines.extend(["", "各节点耗时来自上游完成事件，包含全文生成，不能与首字等待直接相加。", ""])
        for stage, label in stages.items():
            samples = [r["stages_ms"][stage] for r in dim1_rows if stage in r["stages_ms"]]
            if samples:
                lines.append(f"- {label}共 {len(samples)} 条记录，中位数 {statistics.median(samples):.1f} ms")
    lines.extend(["", "| 题号 | " + " | ".join(DIMENSIONS.values()) + " |", "| --- " * 6 + "|"])
    for case_id, result in diagnostics:
        values = ["、".join(result[key]) if result is not None else "未完成" for key in DIMENSIONS]
        lines.append("| " + case_id + " | " + " | ".join(values) + " |")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(
        f"V1_EVAL_DONE overall={overall_ok} dim1={dim1_passed}/{len(cases)} "
        f"guardrails={guardrail_ok}/{len(GUARDRAIL_REGISTRY)} calc={calc_passed}/{calc_total} p95_ms={p95_ms}"
    )
    return 0 if overall_ok else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Run V1 4-dimension automated evaluation suite.")
    parser.add_argument("--mode", choices=["local", "live", "employee"], default="local")
    parser.add_argument(
        "--output",
        default=None,
        help="Path to write Markdown evaluation report.",
    )
    args = parser.parse_args()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
    output = Path(args.output) if args.output else ROOT / "docs" / f"V1_{args.mode}_{stamp}.md"
    print(f"Report: {output}")
    return _run_eval(args.mode, output)


if __name__ == "__main__":
    raise SystemExit(main())
