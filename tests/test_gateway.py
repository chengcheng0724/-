"""End-to-end tests for F04 SSO, F05 two-tier isolation, F06 SSE/UI, M1-06 limits/masking, and F07 feedback."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from gateway.auth import TokenManager
from gateway.config import GatewaySettings, PROJECT_ROOT
from gateway.app import create_app


def _make_client(tmp_path: Path, **overrides: Any) -> TestClient:
    settings = GatewaySettings(
        project_root=PROJECT_ROOT,
        auth_mode="mock",
        session_secret="test-secret-key-hxl",
        token_ttl_seconds=overrides.pop("token_ttl_seconds", 300),
        rate_limit_per_minute=overrides.pop("rate_limit_per_minute", 30),
        db_path=tmp_path / "gateway_test.db",
        kb_markdown_path=PROJECT_ROOT / "data" / "kb_v1" / "01_武汉华兴隆管理制度汇编_V1清洗版.md",
        web_dir=PROJECT_ROOT / "web",
        dify_base_url="http://mock-dify.local/v1",
        dify_general_api_key=overrides.pop("dify_general_api_key", ""),
        dify_aftersales_api_key=overrides.pop("dify_aftersales_api_key", ""),
        dify_fallback_on_error=overrides.pop("dify_fallback_on_error", True),
        admin_user_ids=("dev_admin",),
    )
    app = create_app(settings)
    return TestClient(app)


def _login(client: TestClient, mock_user_id: str) -> str:
    resp = client.post("/api/auth/login", json={"mock_user_id": mock_user_id})
    assert resp.status_code == 200, resp.text
    return resp.json()["access_token"]


def _parse_sse(raw_body: str) -> list[tuple[str, dict[str, Any]]]:
    events: list[tuple[str, dict[str, Any]]] = []
    for block in raw_body.strip().split("\n\n"):
        if not block.strip():
            continue
        ev_name = "message"
        data_lines: list[str] = []
        for ln in block.splitlines():
            if ln.startswith("event:"):
                ev_name = ln[6:].strip()
            elif ln.startswith("data:"):
                data_lines.append(ln[5:].strip())
        if data_lines:
            events.append((ev_name, json.loads("\n".join(data_lines))))
    return events


def test_health_and_web_shell_served(tmp_path: Path) -> None:
    secret_key = "app-very-secret-key-should-not-leak"
    client = _make_client(tmp_path, dify_general_api_key=secret_key)

    health = client.get("/api/health")
    assert health.status_code == 200
    payload = health.json()
    assert payload["status"] == "ok"
    assert payload["kb_clauses_loaded"] > 50
    assert payload["dify_configured_tiers"]["general_policy"] is True
    assert secret_key not in health.text

    home = client.get("/")
    assert home.status_code == 200
    assert "武汉华兴隆" in home.text
    assert secret_key not in home.text


def test_f04_resigned_user_blocked_and_live_revocation(tmp_path: Path) -> None:
    client = _make_client(tmp_path)

    # Pre-resigned user cannot even log in
    resigned = client.post("/api/auth/login", json={"mock_user_id": "emp_resigned"})
    assert resigned.status_code == 403

    # Active user logs in, then is offboarded mid-session -> immediate 403
    token = _login(client, "emp_normal")
    ok_me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert ok_me.status_code == 200

    revoke = client.post("/api/auth/mock/set-active", json={"user_id": "emp_normal", "is_active": False})
    assert revoke.status_code == 200

    blocked_me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert blocked_me.status_code == 403

    blocked_chat = client.post(
        "/api/chat/stream",
        headers={"Authorization": f"Bearer {token}"},
        json={"query": "年假几天", "topic_id": "general_policy"},
    )
    assert blocked_chat.status_code == 403


def test_f04_expired_and_tampered_token_rejected(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    tm = TokenManager("test-secret-key-hxl", ttl_seconds=60)
    expired_token, _ = tm.issue("emp_normal", now=1000.0)

    r1 = client.get("/api/auth/me", headers={"Authorization": f"Bearer {expired_token}"})
    assert r1.status_code == 401

    r2 = client.get("/api/auth/me", headers={"Authorization": "Bearer invalid.token"})
    assert r2.status_code == 401


def test_f05_two_tier_permission_isolation(tmp_path: Path) -> None:
    client = _make_client(tmp_path)

    # Ordinary employee: general_policy authorized, aftersales_tech denied with 403
    normal_tok = _login(client, "emp_normal")
    t_normal = client.get("/api/topics", headers={"Authorization": f"Bearer {normal_tok}"}).json()
    by_id = {item["topic_id"]: item for item in t_normal["topics"]}
    assert by_id["general_policy"]["authorized"] is True
    assert by_id["aftersales_tech"]["authorized"] is False

    denied = client.post(
        "/api/chat/stream",
        headers={"Authorization": f"Bearer {normal_tok}"},
        json={"query": "热泵低水温报警怎么排查？", "topic_id": "aftersales_tech"},
    )
    assert denied.status_code == 403

    # Aftersales engineer: both tiers authorized and accessible
    as_tok = _login(client, "emp_aftersales")
    t_as = client.get("/api/topics", headers={"Authorization": f"Bearer {as_tok}"}).json()
    by_id_as = {item["topic_id"]: item for item in t_as["topics"]}
    assert by_id_as["aftersales_tech"]["authorized"] is True

    allowed = client.post(
        "/api/chat/stream",
        headers={"Authorization": f"Bearer {as_tok}"},
        json={"query": "热泵低水温报警怎么排查？", "topic_id": "aftersales_tech"},
    )
    assert allowed.status_code == 200
    events = _parse_sse(allowed.text)
    done_ev = [d for ev, d in events if ev == "done"][0]
    assert "售后维保与工程运维专属知识层" in done_ev["answer_text"]


def test_f05_f06_fig1_composite_sse_citations_and_no_internal_leaks(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    tok = _login(client, "emp_normal")

    resp = client.post(
        "/api/chat/stream",
        headers={"Authorization": f"Bearer {tok}"},
        json={
            "query": "我本月迟到20分钟、45分钟和3.5小时各1次，底薪4350元，入职2年但社会工龄11年，扣多少钱、年假几天？",
            "topic_id": "general_policy",
        },
    )
    assert resp.status_code == 200
    events = _parse_sse(resp.text)
    event_names = [e[0] for e in events]
    assert event_names[0] == "meta"
    assert "delta" in event_names
    assert "sources" in event_names
    assert event_names[-1] == "done"

    done_payload = [d for ev, d in events if ev == "done"][0]
    ans = done_payload["answer_text"]
    assert "180.00" in ans
    assert "书面警告" in ans
    assert "3 天" in ans
    assert "10 天" in ans
    assert "F09" not in ans
    assert "Python 确定性核算" not in ans

    sources_payload = [d for ev, d in events if ev == "sources"][0]
    cids = {c["clause_id"] for c in sources_payload["citations"]}
    assert "5.2.3.4-B" in cids
    assert "4.2-2.1.3" in cids
    assert len(sources_payload["oa_cards"]) >= 1


def test_m1_06_phone_masking_and_rate_limit(tmp_path: Path) -> None:
    client = _make_client(tmp_path, rate_limit_per_minute=2)
    normal_tok = _login(client, "emp_normal")
    admin_tok = _login(client, "dev_admin")

    # 1st query with a phone number
    r1 = client.post(
        "/api/chat/stream",
        headers={"Authorization": f"Bearer {normal_tok}"},
        json={"query": "我手机号13812345678，请问加班怎么审批？", "topic_id": "general_policy"},
    )
    assert r1.status_code == 200

    # 2nd query allowed
    r2 = client.post(
        "/api/chat/stream",
        headers={"Authorization": f"Bearer {normal_tok}"},
        json={"query": "年假提前几天申请？", "topic_id": "general_policy"},
    )
    assert r2.status_code == 200

    # 3rd query hits rate limit 429
    r3 = client.post(
        "/api/chat/stream",
        headers={"Authorization": f"Bearer {normal_tok}"},
        json={"query": "事假怎么算？", "topic_id": "general_policy"},
    )
    assert r3.status_code == 429
    assert "Retry-After" in r3.headers

    # Admin audit logs show masked phone (138****5678)
    audit = client.get("/api/admin/audit", headers={"Authorization": f"Bearer {admin_tok}"})
    assert audit.status_code == 200
    queries = [item["query_masked"] for item in audit.json()["items"]]
    assert any("138****5678" in q for q in queries)
    assert all("13812345678" not in q for q in queries)


def test_f07_feedback_persistence_and_admin_ops(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    normal_tok = _login(client, "emp_normal")
    admin_tok = _login(client, "dev_admin")

    # Submit accurate & error feedback
    ok_fb = client.post(
        "/api/feedback",
        headers={"Authorization": f"Bearer {normal_tok}"},
        json={
            "message_id": "msg_001",
            "topic_id": "general_policy",
            "query": "加班怎么算",
            "answer_excerpt": "25元/小时对比200%法定基线",
            "rating": "accurate",
        },
    )
    assert ok_fb.status_code == 200

    err_fb = client.post(
        "/api/feedback",
        headers={"Authorization": f"Bearer {normal_tok}"},
        json={
            "message_id": "msg_002",
            "topic_id": "general_policy",
            "query": "请假条附件13987654321",
            "answer_excerpt": "需要三甲证明",
            "rating": "error",
            "error_tag": "数字计算不准",
            "comment": "请核对最新扣款口径",
        },
    )
    assert err_fb.status_code == 200
    err_id = err_fb.json()["feedback"]["id"]
    assert "139****4321" in err_fb.json()["feedback"]["query"]

    # Non-admin blocked from /api/admin/feedback
    forbidden = client.get("/api/admin/feedback", headers={"Authorization": f"Bearer {normal_tok}"})
    assert forbidden.status_code == 403

    # Admin inspects and resolves
    admin_list = client.get("/api/admin/feedback", headers={"Authorization": f"Bearer {admin_tok}"})
    assert admin_list.status_code == 200
    stats = admin_list.json()["stats"]
    assert stats["accurate"] == 1
    assert stats["errors_open"] == 1

    resolve = client.patch(
        f"/api/admin/feedback/{err_id}/resolve",
        headers={"Authorization": f"Bearer {admin_tok}"},
    )
    assert resolve.status_code == 200
    assert resolve.json()["feedback"]["status"] == "resolved"

    after = client.get("/api/admin/feedback", headers={"Authorization": f"Bearer {admin_tok}"}).json()["stats"]
    assert after["errors_open"] == 0
    assert after["errors_resolved"] == 1


def test_f05_live_dify_proxy_mocked_streaming(tmp_path: Path, monkeypatch: Any) -> None:
    server_secret_key = "app-server-only-dify-key-999"
    client = _make_client(
        tmp_path,
        dify_general_api_key=server_secret_key,
        dify_fallback_on_error=False,
    )
    captured: dict[str, Any] = {}

    class _MockStreamResp:
        def raise_for_status(self) -> None:
            return None

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb) -> None:
            return None

        async def aiter_lines(self):
            yield 'data: {"event":"message","conversation_id":"conv_99","message_id":"dify_m1","answer":"依据 5.2.3.4 "}'
            yield 'data: {"event":"message","conversation_id":"conv_99","message_id":"dify_m1","answer":"年假为 3 天。"}'
            yield "data: [DONE]"

    class _MockAsyncClient:
        def __init__(self, *args, **kwargs) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb) -> None:
            return None

        def stream(self, method: str, url: str, headers: dict[str, str], json: dict[str, Any]):
            captured["method"] = method
            captured["url"] = url
            captured["auth_header"] = headers.get("Authorization")
            captured["user"] = json.get("user")
            return _MockStreamResp()

    monkeypatch.setattr("gateway.dify_proxy.httpx.AsyncClient", _MockAsyncClient)

    tok = _login(client, "emp_normal")
    resp = client.post(
        "/api/chat/stream",
        headers={"Authorization": f"Bearer {tok}"},
        json={"query": "入职2年有几天年假？", "topic_id": "general_policy"},
    )
    assert resp.status_code == 200
    assert server_secret_key not in resp.text
    assert captured["auth_header"] == f"Bearer {server_secret_key}"
    assert captured["url"].endswith("/chat-messages")
    assert captured["user"] == "emp_normal"

    events = _parse_sse(resp.text)
    meta = [d for ev, d in events if ev == "meta"][0]
    assert meta["engine_mode"] == "dify_live"
    done = [d for ev, d in events if ev == "done"][0]
    assert done["conversation_id"] == "conv_99"
    assert "5.2.3.4" in done["answer_text"]
    sources = [d for ev, d in events if ev == "sources"][0]
    assert any(c["clause_id"] == "5.2.3.4-B" for c in sources["citations"])


def test_local_calculations_never_fill_missing_personal_data(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    token = _login(client, "emp_normal")

    def ask(query: str) -> str:
        reply = client.post("/api/chat/stream", json={"query": query},
                            headers={"Authorization": f"Bearer {token}"})
        return dict(_parse_sse(reply.text))["done"]["answer_text"]

    leave = ask("我有几天年假？")
    assert "请补充" in leave and "本司工龄" in leave and "社会累计工龄" in leave
    assert "本司工龄 2 年" not in leave
    assert "请补充" in ask("入职2年，年假几天")
    assert "不能小于" in ask("入职5年，社会工龄2年，年假几天")
    assert "提前" in ask("年假要提前多久申请？")
    assert "100.00" not in ask("周末加班能补休吗？")
    assert "100.00" in ask("周末加班4小时怎么算？")
    assert "请补充" in ask("加班5小时能拿多少钱？")
    assert "请补充" in ask("迟到扣多少钱？")
    assert "4350" not in ask("迟到210分钟扣多少")
    assert "请补充" in ask("迟到半天，底薪0元，扣多少钱？")
    assert "具备年终奖发放资格" not in ask("年终奖怎么算？")
    assert "0 天" not in ask("病假需要哪些证明？")
    assert "特殊考勤" in ask("忘记打卡怎么补卡？")
    combined = ask("迟到10分钟，早退35分钟，底薪5000元，周末加班4小时")
    assert "80.00" in combined and "100.00" in combined
    assert "100.00" not in ask("没审批，周末加班4小时")


def test_employee_tools_respect_session_and_scope(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    assert client.get("/api/tools/approvals").status_code == 401
    headers = {"Authorization": f"Bearer {_login(client, 'emp_normal')}"}
    cards = client.get("/api/tools/approvals", headers=headers).json()["items"]
    assert cards and all(not c["deeplink"] for c in cards)
    assert all(set(c) == {"card_id", "title", "tag", "approval_chain", "notice", "deeplink"} for c in cards)
    assert client.post("/api/feedback", headers=headers, json={
        "message_id": "id", "topic_id": "aftersales_tech", "rating": "accurate",
    }).status_code == 403



def test_handbook_pages_and_document_download(tmp_path: Path) -> None:
    from io import BytesIO
    from docx import Document

    client = _make_client(tmp_path)
    assert client.get("/api/sources/pages/28").status_code == 401
    assert client.post("/api/tools/document", json={"title": "请假申请", "text": "明天"}).status_code == 401
    headers = {"Authorization": f"Bearer {_login(client, 'emp_normal')}"}
    assert client.get("/api/sources/pages/46", headers=headers).status_code == 404
    client.app.state.settings.project_root = tmp_path
    pages = tmp_path / "data/raw/policy_pages"
    pages.mkdir(parents=True)
    (pages / "page_28.png").write_bytes(b"test-scan")
    response = client.get("/api/sources/pages/28", headers=headers)
    assert response.content == b"test-scan"
    assert "no-store" in response.headers["Cache-Control"]
    assert client.get("/api/sources/pages/27", headers=headers).status_code == 404
    word = client.post("/api/tools/document", headers=headers,
                       json={"title": "请假申请", "text": "提交日期\n申请说明"})
    assert [p.text for p in Document(BytesIO(word.content)).paragraphs] == ["请假申请", "提交日期", "申请说明"]
    assert "no-store" in word.headers["Cache-Control"]


def test_dingtalk_config_and_oa_links(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setenv("OA_ANNUAL_LEAVE_URL", "https://example.org/leave")
    monkeypatch.setenv("OA_OVERTIME_URL", "javascript:void(0)")
    cfg = GatewaySettings.from_env(tmp_path)
    assert "oa_overtime" not in cfg.oa_links
    client = _make_client(tmp_path)
    client.app.state.settings.oa_links = cfg.oa_links
    headers = {"Authorization": f"Bearer {_login(client, 'emp_normal')}"}
    reply = client.post("/api/chat/stream", json={"query": "年假提前几天申请"}, headers=headers)
    data = dict(_parse_sse(reply.text))
    assert data["sources"]["oa_cards"][0]["deeplink"] == "https://example.org/leave"
    assert "\\n" not in data["done"]["answer_text"]
    cfg = client.app.state.settings
    cfg.web_dir = tmp_path / "web"
    cfg.auth_mode = "dingtalk"
    cfg.dingtalk_corp_id, cfg.dingtalk_app_key = "corp", "app"
    cfg.dingtalk_app_secret = "never-send-this"
    assert client.get("/api/auth/client").json() == {"mode": "dingtalk", "corpId": "corp", "clientId": "app"}
    vendor = cfg.web_dir / "vendor"
    vendor.mkdir(parents=True)
    (vendor / "dingtalk.open.js").touch()
    assert client.get("/api/auth/client").json()["sdkPath"] == "/vendor/dingtalk.open.js"
    assert client.get("/api/auth/mock-users").status_code == 404
    assert client.post("/api/auth/login", json={"mock_user_id": "emp_normal"}).status_code == 400



def test_attendance_requires_pay_only_for_absence(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    headers = {"Authorization": f"Bearer {_login(client, 'emp_normal')}"}

    def ask(query: str) -> str:
        reply = client.post("/api/chat/stream", headers=headers, json={"query": query})
        events = dict(_parse_sse(reply.text))
        assert all("keywords" not in card for card in events["sources"]["oa_cards"])
        return events["done"]["answer_text"]

    for query in ("本月迟到 20 分钟和 45 分钟扣多少钱？", "早退30分钟、31分钟",
                  "迟到30分钟，早退179分钟", "迟到 20 分钟和 45 分钟，月薪4350"):
        answer = ask(query)
        assert "直接扣款合计 80.00 元" in answer
        assert not any(term in answer for term in ("请补充", "日工资", "4350", "旷工折薪"))
    assert "直接扣款合计 50.00 元" in ask("早退2小时59分钟")
    assert "书面警告" in ask("迟到10分钟、20分钟、30分钟")
    assert "月基本工资" not in ask("迟到几次会扣钱？")
    for query in ("早退180分钟", "迟到3小时", "迟到20分钟、181分钟", "早退3.5小时，月薪0元"):
        assert "月基本工资" in ask(query)
    assert "直接扣款合计 130.00 元" in ask("迟到20分钟，早退180分钟，底薪4350元")


def test_dify_stream_fallback_boundary(tmp_path: Path, monkeypatch: Any) -> None:
    client = _make_client(tmp_path, dify_general_api_key="test-key")
    headers = {"Authorization": f"Bearer {_login(client, 'emp_normal')}"}
    chunks: list[str] = []

    class Upstream:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        def stream(self, *args, **kwargs):
            return self

        def raise_for_status(self):
            pass

        async def aiter_lines(self):
            for chunk in chunks:
                if chunk == "disconnect":
                    raise ConnectionError("private upstream error")
                yield "data: " + chunk

    monkeypatch.setattr("gateway.dify_proxy.httpx.AsyncClient", Upstream)

    def send(*lines: str):
        chunks[:] = lines
        resp = client.post("/api/chat/stream", headers=headers, json={"query": "迟到20分钟"})
        assert "private upstream error" not in resp.text
        return _parse_sse(resp.text)

    for failure in ("disconnect", '{"event":"error"}'):
        events = send(failure)
        assert [d["engine_mode"] for e, d in events if e == "meta"] == ["local_fallback"]
        assert events[-1][0] == "done"
    first = '{"event":"message","answer":"部分回答"}'
    for ending in (["disconnect"], ['{"event":"error"}'], []):
        events = send(first, *ending)
        assert [e for e, d in events] == ["meta", "delta", "error"]
        assert events[0][1]["engine_mode"] == "dify_live"
        assert "重试" in events[-1][1]["message"]
    assert [e for e, d in send(first, '{"event":"message_end"}')] == ["meta", "delta", "sources", "done"]
    client.app.state.settings.dify_fallback_on_error = False
    events = send("disconnect")
    assert [e for e, d in events] == ["meta", "error"]


def test_document_and_chat_share_employee_quota(tmp_path: Path) -> None:
    client = _make_client(tmp_path, rate_limit_per_minute=2)
    user = {"Authorization": f"Bearer {_login(client, 'emp_normal')}"}
    other = {"Authorization": f"Bearer {_login(client, 'emp_aftersales')}"}
    draft = {"title": "请假说明", "text": "文书内容不应写入限流日志"}
    assert client.post("/api/chat/stream", headers=user, json={"query": "补卡"}).status_code == 200
    assert client.post("/api/tools/document", headers=user, json=draft).status_code == 200
    limit = client.post("/api/tools/document", headers=user, json=draft)
    assert limit.status_code == 429 and int(limit.headers["Retry-After"]) > 0
    assert client.post("/api/tools/document", headers=other, json=draft).status_code == 200
    assert draft["text"] not in str(client.app.state.storage.list_audit())


def test_dingtalk_directory_resolves_dept_names_and_caches_token(tmp_path: Path, monkeypatch: Any) -> None:
    import asyncio
    from gateway.auth import DingTalkDirectory, get_authorized_topics

    settings = GatewaySettings(
        project_root=PROJECT_ROOT,
        auth_mode="dingtalk",
        db_path=tmp_path / "dt.db",
        dingtalk_corp_id="ding_corp",
        dingtalk_agent_id="5209671871",
        dingtalk_app_key="ding_key",
        dingtalk_app_secret="ding_secret",
    )
    directory = DingTalkDirectory(settings)
    calls: dict[str, int] = {"token": 0, "dept": 0, "user": 0}

    class _FakeResponse:
        def __init__(self, payload: dict[str, Any]) -> None:
            self._payload = payload

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, Any]:
            return self._payload

    class _FakeAsyncClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def aclose(self) -> None:
            return None

        async def post(self, url: str, params=None, json=None, timeout=10.0):
            if url == DingTalkDirectory.TOKEN_URL:
                calls["token"] += 1
                return _FakeResponse({"accessToken": "tok_cached_1", "expireIn": 7200})
            if url == DingTalkDirectory.USER_DETAIL_URL:
                calls["user"] += 1
                uid = (json or {}).get("userid")
                if uid == "u_as":
                    return _FakeResponse(
                        {"errcode": 0, "result": {"userid": "u_as", "name": "张工", "dept_id_list": [101], "active": True}}
                    )
                return _FakeResponse(
                    {"errcode": 0, "result": {"userid": "u_hr", "name": "李明", "dept_id_list": [202], "active": True}}
                )
            if url == DingTalkDirectory.DEPT_DETAIL_URL:
                calls["dept"] += 1
                did = (json or {}).get("dept_id")
                name = "售后维保部" if did == 101 else "综合行政部"
                return _FakeResponse({"errcode": 0, "result": {"dept_id": did, "name": name}})
            raise AssertionError(f"Unexpected URL: {url}")

    monkeypatch.setattr("gateway.auth.httpx.AsyncClient", lambda *a, **kw: _FakeAsyncClient())

    async def _run():
        u1 = await directory.fetch_user_detail("u_as")
        u2 = await directory.fetch_user_detail("u_hr")
        u1_again = await directory.fetch_user_detail("u_as")
        return u1, u2, u1_again

    u1, u2, u1_again = asyncio.run(_run())
    assert calls["token"] == 1
    assert calls["dept"] == 2
    assert u1.departments == ["售后维保部"]
    assert "aftersales_tech" in get_authorized_topics(u1)
    assert u2.departments == ["综合行政部"]
    assert get_authorized_topics(u2) == ["general_policy"]
    assert u1_again.departments == ["售后维保部"]


