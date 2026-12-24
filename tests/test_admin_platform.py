"""Tests for Phase 1 Admin Management Platform upgrade (settings, directory, KB baseline reload, CSV export)."""

from __future__ import annotations

import csv
from io import StringIO
import json
from pathlib import Path
import shutil

from fastapi.testclient import TestClient

from gateway.app import create_app
from gateway.config import GatewaySettings, PROJECT_ROOT
import gateway.kb_status as kb_status_mod


def _make_client(tmp_path: Path, **overrides) -> TestClient:
    kwargs = dict(
        project_root=PROJECT_ROOT,
        auth_mode="mock",
        session_secret="test-admin-platform-secret-0123456789",
        db_path=tmp_path / "admin_platform.db",
        kb_markdown_path=PROJECT_ROOT / "data" / "kb_v1" / "01_武汉华兴隆管理制度汇编_V1清洗版.md",
        web_dir=PROJECT_ROOT / "web",
        admin_user_ids=("dev_admin",),
    )
    kwargs.update(overrides)
    return TestClient(create_app(GatewaySettings(**kwargs)))


def _login(client: TestClient, mock_user_id: str) -> dict[str, str]:
    resp = client.post("/api/auth/login", json={"mock_user_id": mock_user_id})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def test_admin_endpoints_reject_non_admin_403(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    normal_hdr = _login(client, "emp_normal")

    assert client.get("/api/admin/settings", headers=normal_hdr).status_code == 403
    assert client.put("/api/admin/settings", headers=normal_hdr, json={"rate_limit_per_minute": 20}).status_code == 403
    assert client.post("/api/admin/settings/reset", headers=normal_hdr).status_code == 403
    assert client.get("/api/admin/directory/search?q=李", headers=normal_hdr).status_code == 403
    assert client.post("/api/admin/kb/approve-baseline", headers=normal_hdr).status_code == 403
    assert client.get("/api/admin/export/feedback", headers=normal_hdr).status_code == 403
    assert client.get("/api/admin/export/audit", headers=normal_hdr).status_code == 403
    assert client.get("/api/admin/export/insights", headers=normal_hdr).status_code == 403


def test_runtime_settings_hot_update_persistence_and_reset(tmp_path: Path) -> None:
    db_file = tmp_path / "persist.db"
    client = _make_client(tmp_path, db_path=db_file)
    admin_hdr = _login(client, "dev_admin")
    normal_hdr = _login(client, "emp_normal")

    # Initial public config returns defaults and hides admin-only fields
    pub = client.get("/api/config/public", headers=normal_hdr)
    assert pub.status_code == 200
    pub_data = pub.json()
    assert pub_data["announcement_enabled"] is False
    assert "extra_admins" not in pub_data
    assert "bootstrap_admin_ids" not in pub_data
    assert len(pub_data["general_suggestions"]) == 3

    # Reject out-of-range rate limit with 400 (never 403)
    bad = client.put("/api/admin/settings", headers=admin_hdr, json={"rate_limit_per_minute": 2})
    assert bad.status_code == 400

    # Update announcement, suggestions, copy, OA card overrides, aftersales departments, and rate limit
    upd = client.put(
        "/api/admin/settings",
        headers=admin_hdr,
        json={
            "announcement_enabled": True,
            "announcement_text": "2027 新版考勤制度已发布，欢迎体验",
            "policy_subtitle": "华兴隆制度与审批助手",
            "policy_footer": "如有疑问请咨询行政人事部",
            "general_suggestions": ["问题一", "问题二", "问题三", "问题四"],
            "aftersales_suggestions": ["水泵故障怎么查？"],
            "aftersales_departments": ["综合行政部", "售后维保部"],
            "oa_card_overrides": {
                "oa_overtime": {
                    "title": "加班申请（新版）",
                    "approval_chain": "提前1天提交 → 主管 → 人事",
                    "notice": "周六日加班请先获批再打卡",
                }
            },
            "rate_limit_per_minute": 12,
        },
    )
    assert upd.status_code == 200, upd.text
    assert upd.json()["ok"] is True

    # Public config reflects update immediately
    pub2 = client.get("/api/config/public", headers=normal_hdr).json()
    assert pub2["announcement_enabled"] is True
    assert pub2["announcement_text"] == "2027 新版考勤制度已发布，欢迎体验"
    assert pub2["policy_subtitle"] == "华兴隆制度与审批助手"
    assert pub2["policy_footer"] == "如有疑问请咨询行政人事部"
    assert pub2["general_suggestions"] == [["问题一", "问题二", "问题三"], ["问题四"]]
    assert pub2["aftersales_suggestions"] == ["水泵故障怎么查？"]

    # Dynamic aftersales_departments immediately unlocks aftersales_tech for 综合行政部 (emp_normal)
    topics = client.get("/api/topics", headers=normal_hdr).json()
    assert "aftersales_tech" in topics["authorized_topics"]

    # Dynamic OA card override applied on /api/tools/approvals without allowing fake deeplink injection
    cards = {c["card_id"]: c for c in client.get("/api/tools/approvals", headers=normal_hdr).json()["items"]}
    assert cards["oa_overtime"]["title"] == "加班申请（新版）"
    assert cards["oa_overtime"]["approval_chain"] == "提前1天提交 → 主管 → 人事"
    assert cards["oa_overtime"]["notice"] == "周六日加班请先获批再打卡"
    assert cards["oa_overtime"]["deeplink"] == ""

    # Health endpoint reports updated rate limit
    assert client.get("/api/health").json()["rate_limit_per_minute"] == 12

    # Persists across gateway restart (new create_app instance using same SQLite DB)
    client2 = _make_client(tmp_path, db_path=db_file)
    admin_hdr2 = _login(client2, "dev_admin")
    reloaded = client2.get("/api/admin/settings", headers=admin_hdr2).json()
    assert reloaded["settings"]["announcement_enabled"] is True
    assert reloaded["settings"]["rate_limit_per_minute"] == 12

    # Reset restores defaults
    rst = client2.post("/api/admin/settings/reset", headers=admin_hdr2)
    assert rst.status_code == 200
    pub3 = client2.get("/api/config/public", headers=admin_hdr2).json()
    assert pub3["announcement_enabled"] is False
    assert pub3["policy_subtitle"] == "今天有什么可以帮你？"


def test_dynamic_admin_grant_revoke_bootstrap_lock_and_directory_search(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    admin_hdr = _login(client, "dev_admin")
    normal_hdr = _login(client, "emp_normal")

    # Search mock directory
    search = client.get("/api/admin/directory/search?q=李明", headers=admin_hdr)
    assert search.status_code == 200
    items = search.json()["items"]
    assert len(items) == 1
    assert items[0]["user_id"] == "emp_normal"
    assert items[0]["is_admin"] is False

    # Grant admin to emp_normal
    grant = client.put(
        "/api/admin/settings",
        headers=admin_hdr,
        json={"extra_admins": [{"user_id": "emp_normal", "name": "李明", "departments": ["综合行政部"]}]},
    )
    assert grant.status_code == 200

    # emp_normal immediately gains admin access without restarting gateway
    me = client.get("/api/auth/me", headers=normal_hdr).json()["user"]
    assert me["is_admin"] is True
    assert client.get("/api/admin/settings", headers=normal_hdr).status_code == 200

    # Even if extra_admins is emptied, bootstrap admin (dev_admin) stays locked as admin
    revoke = client.put("/api/admin/settings", headers=admin_hdr, json={"extra_admins": []})
    assert revoke.status_code == 200
    assert client.get("/api/admin/settings", headers=admin_hdr).status_code == 200
    assert client.get("/api/admin/settings", headers=normal_hdr).status_code == 403


def test_csv_export_utf8_bom_masked_and_formula_safe(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    admin_hdr = _login(client, "dev_admin")
    normal_hdr = _login(client, "emp_normal")

    # Submit feedback with sensitive phone & spreadsheet formula payload
    fb = client.post(
        "/api/feedback",
        headers=normal_hdr,
        json={
            "message_id": "msg_csv_test",
            "topic_id": "general_policy",
            "query": "=SUM(A1:A2) 我手机号13812345678底薪5000元",
            "answer_excerpt": "示例摘要",
            "rating": "error",
            "error_tag": "口径有误",
            "comment": "+cmd|' /C calc'!A0",
        },
    )
    assert fb.status_code == 200

    for kind in ("feedback", "audit", "insights"):
        resp = client.get(f"/api/admin/export/{kind}", headers=admin_hdr)
        assert resp.status_code == 200
        assert "text/csv" in resp.headers["content-type"]
        raw = resp.content
        assert raw.startswith(b"\xef\xbb\xbf")  # UTF-8 BOM for Excel
        text = raw.decode("utf-8-sig")
        rows = list(csv.reader(StringIO(text)))
        assert len(rows) >= 2
        assert "13812345678" not in text
        if kind == "feedback":
            assert "'=SUM(A1:A2)" in text
            assert "'+cmd|" in text
            assert "138****5678" in text


def test_admin_kb_baseline_hot_reload_without_restart(tmp_path: Path, monkeypatch) -> None:
    # Copy kb_v1 markdown files into isolated tmp folder with stale approved_version.json
    kb_dir = tmp_path / "kb_v1"
    kb_dir.mkdir()
    src_kb = PROJECT_ROOT / "data" / "kb_v1"
    for md in src_kb.glob("*.md"):
        shutil.copy2(md, kb_dir / md.name)
    stale_baseline = {
        "files": kb_status_mod.fingerprint(kb_dir, [])["files"],
        "index": {
            "01_武汉华兴隆管理制度汇编_V1清洗版.md": "stale_digest_1",
            "02_跨章联动规则矩阵.md": "stale_digest_2",
            "03_未入库外部制度边界声明.md": "stale_digest_3",
        },
    }
    (kb_dir / "approved_version.json").write_text(json.dumps(stale_baseline, ensure_ascii=False), encoding="utf-8")

    fake_docs = [
        {"name": "01_武汉华兴隆管理制度汇编_V1清洗版.md", "status": "completed", "ready": 107, "segments": 107, "digest": "fresh_digest_1"},
        {"name": "02_跨章联动规则矩阵.md", "status": "completed", "ready": 10, "segments": 10, "digest": "fresh_digest_2"},
        {"name": "03_未入库外部制度边界声明.md", "status": "completed", "ready": 13, "segments": 13, "digest": "fresh_digest_3"},
    ]

    async def fake_read_index(base, dataset, key, verify_folder=None):
        _ = (base, dataset, key, verify_folder)
        return list(fake_docs)

    monkeypatch.setattr(kb_status_mod, "read_index", fake_read_index)

    client = _make_client(
        tmp_path,
        kb_markdown_path=kb_dir / "01_武汉华兴隆管理制度汇编_V1清洗版.md",
        datasets={"general_policy": ("ds_test_01", "dataset-key-test")},
    )
    admin_hdr = _login(client, "dev_admin")

    # Initially stale baseline -> KB state is changed and local sources/rules are paused
    kb_before = client.get("/api/admin/kb-status", headers=admin_hdr).json()
    general_before = next(t for t in kb_before["tiers"] if t["topic_id"] == "general_policy")
    assert general_before["remote"]["state"] == "changed"
    assert client.get("/api/sources/lookup?q=年假", headers=admin_hdr).status_code == 503

    # Trigger one-click online baseline reload
    reloaded = client.post("/api/admin/kb/approve-baseline", headers=admin_hdr)
    assert reloaded.status_code == 200, reloaded.text
    assert reloaded.json()["remote"]["state"] == "verified"

    # Without restarting gateway, KB state is now verified and local lookup works immediately
    kb_after = client.get("/api/admin/kb-status", headers=admin_hdr).json()
    general_after = next(t for t in kb_after["tiers"] if t["topic_id"] == "general_policy")
    assert general_after["remote"]["state"] == "verified"
    assert client.get("/api/sources/lookup?q=年假", headers=admin_hdr).status_code == 200


def test_web_shell_cache_control_and_module_compat(tmp_path: Path):
    client = _make_client(tmp_path)
    root = client.get("/")
    assert root.status_code == 200
    assert "no-store" in root.headers.get("cache-control", "")
    assert "no-cache" in root.headers.get("cache-control", "")

    for asset in ("/app.js", "/client.js", "/panels.js", "/workspace.css"):
        resp = client.get(asset)
        assert resp.status_code == 200, asset
        cc = resp.headers.get("cache-control", "")
        assert "no-cache" in cc and "must-revalidate" in cc, f"{asset}: {cc}"

    panels_js = client.get("/panels.js").text
    assert "import * as clientModule from \"./client.js\"" in panels_js
    assert "import { session, api, login, toggleActive, refreshPublicConfig }" not in panels_js
