"""Tests for F16 ops insights/KB status, M8-04 role-gated template, and F03/F17/F19 artifacts."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from gateway.app import create_app
from gateway.config import GatewaySettings, PROJECT_ROOT


def _make_client(tmp_path: Path) -> TestClient:
    settings = GatewaySettings(
        project_root=PROJECT_ROOT,
        auth_mode="mock",
        session_secret="test-ops-secret",
        db_path=tmp_path / "ops_test.db",
        kb_markdown_path=PROJECT_ROOT / "data" / "kb_v1" / "01_武汉华兴隆管理制度汇编_V1清洗版.md",
        web_dir=PROJECT_ROOT / "web",
        admin_user_ids=("dev_admin",),
    )
    return TestClient(create_app(settings))


def _login(client: TestClient, mock_user_id: str) -> dict[str, str]:
    tok = client.post("/api/auth/login", json={"mock_user_id": mock_user_id}).json()["access_token"]
    return {"Authorization": f"Bearer {tok}"}


def test_f16_admin_kb_status_and_query_insights(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    normal_hdr = _login(client, "emp_normal")
    admin_hdr = _login(client, "dev_admin")

    # Non-admin blocked on both new admin endpoints
    assert client.get("/api/admin/kb-status", headers=normal_hdr).status_code == 403
    assert client.get("/api/admin/insights", headers=normal_hdr).status_code == 403

    # Generate hit, boundary refusal, and cross-tier 403 audit events
    assert client.post(
        "/api/chat/stream",
        headers=normal_hdr,
        json={"query": "年假提前几天申请？13812345678", "topic_id": "general_policy"},
    ).status_code == 200
    assert client.post(
        "/api/chat/stream",
        headers=normal_hdr,
        json={"query": "出差报销标准一天多少？", "topic_id": "general_policy"},
    ).status_code == 200
    assert client.post(
        "/api/chat/stream",
        headers=normal_hdr,
        json={"query": "热泵故障", "topic_id": "aftersales_tech"},
    ).status_code == 403

    kb_resp = client.get("/api/admin/kb-status", headers=admin_hdr)
    assert kb_resp.status_code == 200
    tiers = {t["topic_id"]: t for t in kb_resp.json()["tiers"]}
    assert tiers["general_policy"]["indexed_clauses"] > 100
    assert len(tiers["general_policy"]["documents"]) >= 3
    assert tiers["aftersales_tech"]["documents"] == []

    ins_resp = client.get("/api/admin/insights", headers=admin_hdr)
    assert ins_resp.status_code == 200
    insights = ins_resp.json()["insights"]
    assert insights["total_queries"] == 2
    assert insights["by_hit_status"]["hit"] == 1
    assert insights["by_hit_status"]["boundary_refusal"] == 1
    assert insights["cross_tier_denied_count"] == 1
    assert any("138****5678" in item["query_masked"] for item in insights["top_queries"])
    assert all("13812345678" not in item["query_masked"] for item in insights["top_queries"])


def test_m8_04_aftersales_draft_template_role_gated() -> None:
    tools_js = (PROJECT_ROOT / "web" / "tools.js").read_text(encoding="utf-8")
    assert "aftersalesTemplates" in tools_js
    assert "售后现场故障处理摘要" in tools_js
    assert 'authorized_topics?.includes("aftersales_tech")' in tools_js


def test_f03_f17_f19_deploy_and_eval_deliverables_exist() -> None:
    nginx_conf = (PROJECT_ROOT / "deploy" / "gateway" / "nginx.conf").read_text(encoding="utf-8")
    assert "location ^~ /console" in nginx_conf
    assert "return 403;" in nginx_conf
    assert "proxy_buffering off;" in nginx_conf

    for rel in (
        "deploy/gateway/Dockerfile",
        "deploy/gateway/docker-compose.yml",
        "scripts/backup_gateway_db.ps1",
        "scripts/run_v1_eval.py",
        "docs/F03_F19_生产部署与日常运维手册.md",
        "docs/V1_自动化四维盲测验收报告.md",
    ):
        assert (PROJECT_ROOT / rel).is_file(), f"Missing deliverable: {rel}"
