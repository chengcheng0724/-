"""Exercise additional employee prompts against a configured Dify app without local failover."""
import argparse
import json
from pathlib import Path
import re
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
from scripts.run_v1_eval import GatewaySettings, TestClient, create_app, _parse_sse, _FirstDelta


def run(output):
    env = GatewaySettings.from_env(ROOT)
    if not env.dify_general_api_key or not env.datasets.get("general_policy"):
        raise SystemExit("需配置 Dify 应用与对应知识库。")
    prompts = (ROOT / "data/eval/employee_dialogues.jsonl").read_text(encoding="utf-8-sig")
    cases = [json.loads(line) for line in prompts.splitlines() if line.strip()]
    rows = []
    with tempfile.TemporaryDirectory() as tmp:
        settings = GatewaySettings(db_path=Path(tmp)/"eval.db", auth_mode="mock",
            rate_limit_per_minute=150, datasets=env.datasets,
            dify_base_url=env.dify_base_url, dify_general_api_key=env.dify_general_api_key,
            dify_fallback_on_error=False)
        clock = _FirstDelta(create_app(settings))
        with TestClient(clock) as client:
            cid = ""
            for c in cases:
                login = client.post("/api/auth/login",json={"mock_user_id":"emp_normal"}).raise_for_status()
                headers = {"Authorization":"Bearer "+login.json()["access_token"]}
                response = client.post("/api/chat/stream",headers=headers,json={
                    "prefer_rules":True,"topic_id":"general_policy","query":c["query"],
                    "conversation_id":cid if c.get("follow") else ""})
                parsed = _parse_sse(response.text)
                text = re.sub(r"[\s*'‘’]", "", parsed["answer_text"])
                reasons = []
                if not parsed["complete"]:
                    reasons.append("流不完整")
                if c.get("follow") and not cid:
                    reasons.append("上轮未返回会话")
                if parsed["engine_mode"] != c["engine"]:
                    reasons.append("分流")
                if re.search(r"<think>|general_policy|aftersales_tech|llm_router|code_calc",text):
                    reasons.append("内部标识")
                for pattern in c["match"]:
                    if not re.search(pattern,text):
                        reasons.append("核对 " + pattern.replace("|","或"))
                cid = json.loads(response.text.split("event: done\ndata: ")[-1]).get("conversation_id","") if parsed["complete"] else ""
                rows.append((c, parsed["engine_mode"], round(clock.ms or 0), reasons))
                print(c["id"],parsed["engine_mode"],reasons,flush=True)
    passed = sum(not r[3] for r in rows)
    lines = ["# 员工路径扩展问法实测", "",
             f"共 {len(rows)} 轮，自动检查通过 {passed} 轮。含 5 组双轮对话。关闭故障回退，使用模拟员工身份和真实 Dify 应用。",
             "检查流完整性、路由、指定文字或金额、内部标识及会话续接。匹配通过仍需抽查事实、引用和合规性。耗时仅计到网关首个正文帧。","",
             "| 编号 | 类别 | 提问 | 路由 | 首字 ms | 结果 |","|---|---|---|---|---:|---|"]
    for c, engine, ms, reasons in rows:
        lines.append(f"| {c['id']} | {c['group']} | {c['query']} | {engine} | {ms} | {'，'.join(reasons) or '通过'} |")
    output.write_text("\n".join(lines)+"\n", encoding="utf-8")
    return int(passed != len(rows))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output",type=Path,required=True)
    raise SystemExit(run(parser.parse_args().output))
