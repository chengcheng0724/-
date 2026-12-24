"""FastAPI application entrypoint for DingTalk SSO, two-tier proxy, and feedback loop."""

from __future__ import annotations

import asyncio
import csv
from datetime import datetime, timezone
from io import BytesIO, StringIO
import json
from pathlib import Path
import re
from typing import Any, Literal

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .auth import (
    AuthUser,
    DingTalkDirectory,
    MockDirectory,
    TokenError,
    TokenManager,
    get_authorized_topics,
)
from .config import GatewaySettings, OA_CARDS_CATALOG, TOPICS
from .dify_proxy import format_sse, stream_chat_events
from .rate_limit import SlidingWindowRateLimiter
from .retriever_local import LocalPolicyRetriever
from .storage import GatewayStorage
from .conversations import Conversations
from .kb_status import IndexMonitor
from .approvals import ApprovalDirectory
from .runtime_settings import RuntimeSettingsStore
from .doc_ingest import (
    DOC_TYPES,
    MAX_UPLOAD_BYTES,
    TIER_LABELS,
    DocumentIngestError,
    ScannedPdfError,
    analyze_content_overlap,
    build_deduplicated_text,
    classify_document,
    delete_kb_document,
    extract_document_text,
    import_job_to_kb,
    is_protected_doc,
    list_existing_kb_docs,
    preview_chunks,
    sync_dify_job_status,
)


class NoCacheStaticFiles(StaticFiles):
    """Prevent DingTalk WebView heuristic caching from mixing stale JS/CSS across deploys."""

    async def get_response(self, path: str, scope) -> Response:
        response = await super().get_response(path, scope)
        lower = path.replace("\\", "/").lower().lstrip("/")
        if lower.endswith((".html", ".htm")):
            response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
            response.headers["Pragma"] = "no-cache"
            response.headers["Expires"] = "0"
        elif lower.startswith("vendor/") and lower.endswith(".js"):
            response.headers["Cache-Control"] = "public, max-age=86400"
        elif lower.startswith("scenes/") and lower.endswith((".webp", ".svg", ".png", ".jpg")):
            response.headers["Cache-Control"] = "public, max-age=3600"
        elif lower.endswith((".js", ".css")) or lower == "logo.svg":
            response.headers["Cache-Control"] = "no-cache, must-revalidate"
            response.headers["Pragma"] = "no-cache"
        return response


def _csv_cell(value: Any) -> str:
    """Neutralize spreadsheet formula injection while preserving readable text."""
    text = str(value if value is not None else "")
    if text and text[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + text
    return text


def _build_csv_bytes(headers: list[str], rows: list[list[Any]]) -> bytes:
    buf = StringIO()
    writer = csv.writer(buf)
    writer.writerow([_csv_cell(h) for h in headers])
    for row in rows:
        writer.writerow([_csv_cell(col) for col in row])
    return ("\ufeff" + buf.getvalue()).encode("utf-8")


class LoginRequest(BaseModel):
    """Login request supporting mock user selection or DingTalk OAuth2 auth_code."""

    mock_user_id: str | None = Field(default=None, description="Mock 模式下选择测试账号")
    auth_code: str | None = Field(default=None, description="钉钉免登临时授权码")


class MockActiveRequest(BaseModel):
    """Developer testing toggle to simulate live offboarding / revocation (F04)."""

    user_id: str
    is_active: bool


class ChatStreamRequest(BaseModel):
    """Authenticated chat request scoped to an authorized knowledge tier."""

    query: str = Field(..., min_length=1, max_length=4000)
    topic_id: str = Field(default="general_policy")
    conversation_id: str = Field(default="", max_length=160)
    prefer_rules: bool = False


class SavedSources(BaseModel):
    refs: list[str] = Field(min_length=1, max_length=16)
    saved: bool


class DraftRequest(BaseModel):
    template_id: Literal["general", "aftersales_summary"] = "general"
    title: str = Field(min_length=1, max_length=80)
    text: str = Field(min_length=1, max_length=12000)


class FeedbackRequest(BaseModel):
    """Employee feedback payload ('回答准确' or '内容有误·一键纠错', F07)."""

    message_id: str = Field(..., min_length=1, max_length=64)
    topic_id: str = Field(default="general_policy")
    query: str = Field(default="", max_length=2000)
    answer_excerpt: str = Field(default="", max_length=2000)
    rating: Literal["accurate", "error"]
    error_tag: str = Field(default="", max_length=100)
    comment: str = Field(default="", max_length=2000)


class AdminSettingsUpdate(BaseModel):
    """Partial or full runtime configuration update from the admin console."""

    announcement_enabled: bool | None = None
    announcement_text: str | None = None
    policy_subtitle: str | None = None
    aftersales_subtitle: str | None = None
    policy_footer: str | None = None
    aftersales_footer: str | None = None
    general_suggestions: list[Any] | None = None
    aftersales_suggestions: list[str] | None = None
    extra_admins: list[Any] | None = None
    aftersales_departments: list[str] | None = None
    oa_card_overrides: dict[str, dict[str, str]] | None = None
    rate_limit_per_minute: int | None = None


class DocPreviewRequest(BaseModel):
    chunk_mode: Literal["auto", "heading"] = "auto"
    target_tier: Literal["general_policy", "aftersales_tech"] | None = None
    dedup_mode: Literal["keep_all", "drop_duplicates", "drop_similar", "custom_drop"] = "keep_all"
    drop_block_indices: list[int] | None = None


class DocImportConfirmRequest(BaseModel):
    final_doc_type: str = Field(..., min_length=1, max_length=60)
    final_tier: Literal["general_policy", "aftersales_tech"]
    chunk_mode: Literal["auto", "heading"] = "auto"
    replace_existing: bool = False
    dedup_mode: Literal["keep_all", "drop_duplicates", "drop_similar", "custom_drop"] = "keep_all"
    drop_block_indices: list[int] | None = None
    effective_date: str = Field(default="", max_length=20)
    priority_mode: bool = False
    supersede_doc_name: str = Field(default="", max_length=160)


def create_app(settings: GatewaySettings | None = None) -> FastAPI:
    """Build and configure the FastAPI gateway instance."""
    cfg = settings or GatewaySettings.from_env()
    if cfg.auth_mode not in {"mock", "dingtalk"}:
        raise ValueError("AUTH_MODE 必须是 mock 或 dingtalk")
    if cfg.production:
        if cfg.auth_mode != "dingtalk" or not all((cfg.dingtalk_app_key, cfg.dingtalk_app_secret, cfg.dingtalk_corp_id)):
            raise ValueError("生产网关需要有效的钉钉登录配置")
        if len(cfg.session_secret) < 32 or cfg.session_secret in (
            "dev-local-hxl-secret-change-in-prod", "change-me-in-production-hxl-secret"
        ):
            raise ValueError("生产网关需要独立的 SESSION_SECRET，至少 32 位")
        if not cfg.admin_user_ids or "dev_admin" in cfg.admin_user_ids:
            raise ValueError("请配置正式钉钉管理员账号")
        if cfg.shared_dify_key:
            raise ValueError("专题应用凭证重复。未启用售后时请将对应密钥留空")
    app = FastAPI(
        title="武汉华兴隆企业内部 AI 知识与协同平台网关",
        version="0.1.0",
        docs_url=None if cfg.production else "/api/docs",
        openapi_url=None if cfg.production else "/openapi.json",
        redoc_url=None,
    )

    storage = GatewayStorage(cfg.db_path)
    runtime_settings = RuntimeSettingsStore(cfg, storage)
    conversations = Conversations()
    retriever = LocalPolicyRetriever(cfg.kb_markdown_path)
    monitor = IndexMonitor(cfg)
    app.state.monitor = monitor
    app.state.runtime_settings = runtime_settings

    async def local_available():
        state = (await monitor.status())["state"]
        return state == "verified" or (state == "unconfigured" and
                (cfg.auth_mode == "mock" or not cfg.dify_general_api_key))

    async def require_current_edition():
        if not await local_available():
            raise HTTPException(503, "当前无法确认制度版本，请稍后再查看原文。")
    token_manager = TokenManager(cfg.session_secret, ttl_seconds=cfg.token_ttl_seconds)
    mock_directory = MockDirectory(
        admin_user_ids=cfg.admin_user_ids,
        admin_ids_provider=runtime_settings.admin_user_ids,
    )
    dingtalk_directory = DingTalkDirectory(
        cfg,
        admin_ids_provider=runtime_settings.admin_user_ids,
    )
    forms = ApprovalDirectory(cfg, dingtalk_directory)
    rate_limiter = SlidingWindowRateLimiter(
        max_requests=runtime_settings.rate_limit_per_minute(),
        window_seconds=60,
    )

    def user_topics(user: AuthUser) -> list[str]:
        return get_authorized_topics(user, aftersales_departments=runtime_settings.aftersales_departments())

    def public_user(user: AuthUser) -> dict[str, Any]:
        return user.to_public_dict(aftersales_departments=runtime_settings.aftersales_departments())

    app.state.settings = cfg
    app.state.storage = storage
    app.state.retriever = retriever
    app.state.token_manager = token_manager
    app.state.mock_directory = mock_directory
    app.state.dingtalk_directory = dingtalk_directory
    app.state.rate_limiter = rate_limiter

    async def get_current_active_user(
        authorization: str | None = Header(default=None),
    ) -> AuthUser:
        if not authorization or not authorization.lower().startswith("bearer "):
            raise HTTPException(status_code=401, detail="缺少 Bearer 访问令牌，请先完成钉钉免登认证")
        raw_token = authorization.split(" ", 1)[1].strip()
        try:
            claims = token_manager.verify(raw_token)
        except TokenError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc

        user_id = str(claims["sub"])
        if cfg.auth_mode == "dingtalk":
            if not dingtalk_directory.is_configured:
                raise HTTPException(status_code=503, detail="钉钉企业凭证未配置")
            user = await dingtalk_directory.fetch_user_detail(user_id)
        else:
            user = mock_directory.get_user(user_id)

        if user is None or not user.is_active:
            raise HTTPException(
                status_code=403,
                detail="该账号已离职或移出企业通讯录，访问权限已实时失效（403）",
            )
        return user

    def require_admin(user: AuthUser = Depends(get_current_active_user)) -> AuthUser:
        if not user.is_admin:
            raise HTTPException(status_code=403, detail="仅系统运维管理员可访问此接口（403）")
        return user

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "auth_mode": cfg.auth_mode,
            "kb_clauses_loaded": len(retriever.entries),
            "dify_configured_tiers": {
                "general_policy": bool(cfg.dify_general_api_key),
                "aftersales_tech": bool(cfg.dify_key_for_topic("aftersales_tech")),
            },
            "token_ttl_seconds": cfg.token_ttl_seconds,
            "rate_limit_per_minute": rate_limiter.max_requests,
        }

    @app.get("/api/auth/client")
    async def client_settings() -> dict[str, str]:
        info = {"mode": cfg.auth_mode}
        if cfg.auth_mode == "dingtalk":
            info.update(corpId=cfg.dingtalk_corp_id, clientId=cfg.dingtalk_app_key)
            if (cfg.web_dir / "vendor" / "dingtalk.open.js").is_file():
                info["sdkPath"] = "/vendor/dingtalk.open.js"
        return info

    @app.get("/api/auth/mock-users")
    async def list_mock_users() -> dict[str, Any]:
        if cfg.auth_mode != "mock":
            raise HTTPException(status_code=404, detail="当前非 Mock 模式")
        return {
            "auth_mode": cfg.auth_mode,
            "users": [public_user(u) for u in mock_directory.list_users()],
        }

    @app.post("/api/auth/login")
    async def login(body: LoginRequest) -> dict[str, Any]:
        if cfg.auth_mode == "dingtalk":
            if not body.auth_code:
                raise HTTPException(status_code=400, detail="钉钉免登模式须提供 auth_code")
            if not dingtalk_directory.is_configured:
                raise HTTPException(status_code=503, detail="钉钉 AppKey / AppSecret 尚未配置")
            try:
                user = await dingtalk_directory.authenticate_auth_code(body.auth_code)
            except PermissionError as exc:
                raise HTTPException(status_code=403, detail=str(exc)) from exc
        else:
            target_id = (body.mock_user_id or "emp_normal").strip()
            user = mock_directory.get_user(target_id)
            if user is None:
                raise HTTPException(status_code=404, detail=f"未找到测试账号：{target_id}")

        if not user.is_active:
            storage.record_audit(
                user_id=user.user_id,
                user_name=user.name,
                departments=user.departments,
                topic_id="auth",
                action="login_blocked_inactive",
                status_code=403,
            )
            raise HTTPException(
                status_code=403,
                detail=f"员工 {user.name} 已离职或被管理员停权，禁止发放访问令牌（403）",
            )

        token, expires_at = token_manager.issue(user.user_id)
        storage.record_audit(
            user_id=user.user_id,
            user_name=user.name,
            departments=user.departments,
            topic_id="auth",
            action="login_success",
            status_code=200,
        )
        return {
            "access_token": token,
            "token_type": "Bearer",
            "expires_at": expires_at,
            "ttl_seconds": cfg.token_ttl_seconds,
            "user": public_user(user),
        }

    @app.get("/api/auth/me")
    async def auth_me(user: AuthUser = Depends(get_current_active_user)) -> dict[str, Any]:
        return {"user": public_user(user)}

    @app.get("/api/config/public")
    async def public_runtime_config(user: AuthUser = Depends(get_current_active_user)) -> dict[str, Any]:
        _ = user
        return runtime_settings.public_config()

    @app.post("/api/auth/mock/set-active")
    async def set_mock_active(body: MockActiveRequest) -> dict[str, Any]:
        if cfg.auth_mode != "mock":
            raise HTTPException(status_code=404, detail="仅 Mock 模式支持模拟在职状态切换")
        updated = mock_directory.set_active(body.user_id, body.is_active)
        if updated is None:
            raise HTTPException(status_code=404, detail=f"未找到测试账号：{body.user_id}")
        return {"user": public_user(updated)}

    @app.get("/api/topics")
    async def list_topics(user: AuthUser = Depends(get_current_active_user)) -> dict[str, Any]:
        authorized = set(user_topics(user))
        pub = runtime_settings.public_config()
        items = []
        for spec in TOPICS.values():
            has_access = spec.topic_id in authorized
            if not has_access:
                sample_questions: list[str] = []
            elif spec.topic_id == "general_policy":
                sample_questions = [q for batch in pub["general_suggestions"] for q in batch]
            elif spec.topic_id == "aftersales_tech":
                sample_questions = list(pub["aftersales_suggestions"])
            else:
                sample_questions = list(spec.sample_questions)
            items.append(
                {
                    "topic_id": spec.topic_id,
                    "name": spec.name,
                    "badge": spec.badge,
                    "tier": spec.tier,
                    "description": spec.description,
                    "authorized": has_access,
                    "sample_questions": sample_questions,
                }
            )
        return {"topics": items, "authorized_topics": list(authorized)}

    def approval_card(card: dict[str, Any], links: dict[str, Any]) -> dict[str, Any]:
        public = {key: card[key] for key in ("card_id", "title", "tag", "approval_chain", "notice")}
        target = links.get(card["card_id"], "")
        if isinstance(target, list):
            if card["card_id"] == "oa_leave_general":
                public.update(title="请假申请", approval_chain="按时长选表单 → 选择请假类型 → 按钉钉流程提交审批")
            public = runtime_settings.merge_oa_card(public)
            return {**public, "deeplink": "", "choices": target}
        if card["card_id"] == "oa_special_attendance" and target and card["card_id"] in cfg.oa_processes and card["card_id"] not in cfg.oa_links:
            public.update(title="补卡申请（新）", notice="用于漏卡补登。其他考勤异常请先向行政人事部核实办理方式。")
        public = runtime_settings.merge_oa_card(public)
        return {**public, "deeplink": target}

    @app.get("/api/tools/approvals")
    async def approvals(user: AuthUser = Depends(get_current_active_user)) -> dict[str, Any]:
        links, _ = await forms.lookup(user)
        return {"items": [approval_card(c, links) for c in OA_CARDS_CATALOG]}

    def consume_quota(user: AuthUser, topic_id: str, query: str = "") -> int:
        allowed, remaining, retry_after = rate_limiter.check(user.user_id)
        if not allowed:
            storage.record_audit(
                user_id=user.user_id,
                user_name=user.name,
                departments=user.departments,
                topic_id=topic_id,
                action="rate_limited",
                status_code=429,
                query=query,
            )
            raise HTTPException(
                status_code=429,
                detail=f"请求过于频繁，请 {retry_after} 秒后再试（单用户限流保护）",
                headers={"Retry-After": str(retry_after)},
            )
        return remaining

    async def document_quota(user: AuthUser = Depends(get_current_active_user)) -> int:
        # Check the shared limiter on the event loop, before entering the DOCX worker.
        return consume_quota(user, "document")

    @app.post("/api/tools/document")
    def document(body: DraftRequest, remaining: int = Depends(document_quota),
                 user: AuthUser = Depends(get_current_active_user)) -> Response:
        if body.template_id == "aftersales_summary" or body.title.strip() == "售后现场故障处理摘要":
            if "aftersales_tech" not in user_topics(user):
                raise HTTPException(403, "当前账号未获售后摘要授权")
        from docx import Document
        from docx.shared import Pt
        from docx.oxml.ns import qn

        if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", body.text + body.title):
            raise HTTPException(422, "请移除无法识别的特殊字符后重试")
        doc = Document()
        font = doc.styles["Normal"].font
        font.name, font.size = "Microsoft YaHei", Pt(11)
        doc.styles["Normal"].element.rPr.rFonts.set(qn("w:eastAsia"), "微软雅黑")
        doc.styles["Normal"].paragraph_format.line_spacing = 1.5
        heading = doc.add_paragraph()
        heading.alignment = 1
        title = heading.add_run(body.title)
        title.bold, title.font.size = True, Pt(18)
        for line in body.text.splitlines():
            doc.add_paragraph(line)
        output = BytesIO()
        doc.save(output)
        return Response(output.getvalue(), media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                        headers={"Cache-Control": "no-store", "Content-Disposition": "attachment; filename=draft.docx",
                                 "X-RateLimit-Remaining": str(remaining)})

    @app.post("/api/chat/stream")
    async def chat_stream(
        body: ChatStreamRequest,
        request: Request,
        user: AuthUser = Depends(get_current_active_user),
    ):
        remaining = consume_quota(user, body.topic_id, body.query)

        authorized = set(user_topics(user))
        if body.topic_id not in TOPICS or body.topic_id not in authorized:
            storage.record_audit(
                user_id=user.user_id,
                user_name=user.name,
                departments=user.departments,
                topic_id=body.topic_id,
                action="cross_tier_denied",
                status_code=403,
                query=body.query,
                hit_status="denied",
            )
            raise HTTPException(
                status_code=403,
                detail="越权访问拦截：当前部门仅授权访问全员公开制度库，无权调用售后/工程专属知识库（403）",
            )

        async def _sse_generator():
            managed = body.prefer_rules or cfg.auth_mode == "dingtalk"
            query, upstream = body.query, body.conversation_id
            if managed:
                context_key, subject, upstream, query = conversations.begin(user, body.topic_id, upstream, query)
            final_mode = "local_fallback"
            final_latency = 0
            action = "chat_interrupted"
            hit_status = "error"
            citations_count = 0
            try:
                async for item in stream_chat_events(
                    settings=cfg,
                    retriever=retriever,
                    user=user,
                    query=query,
                    topic_id=body.topic_id,
                    conversation_id=upstream,
                    prefer_rules=body.prefer_rules,
                    local_available=body.topic_id != "general_policy" or await local_available(),
                    aftersales_departments=runtime_settings.aftersales_departments(),
                ):
                    if await request.is_disconnected():
                        break
                    ev = item["event"]
                    data = item["data"]
                    if ev == "sources":
                        cards = data.get("oa_cards", [])
                        links, _ = await forms.lookup(user) if cards else ({}, "")
                        data["oa_cards"] = [approval_card(c, links) for c in cards]
                        citations_count = len(data.get("citations") or [])
                    if ev == "meta":
                        final_mode = str(data.get("engine_mode", final_mode))
                    if ev == "error":
                        action = "chat_error"
                        hit_status = "error"
                    if ev == "done":
                        if managed:
                            conversations.finish(context_key, subject, data, data.pop("mixed", False))
                        action = "chat_query"
                        final_mode = str(data.get("engine_mode", final_mode))
                        final_latency = int(data.get("latency_ms", 0))
                        ans = str(data.get("answer_text") or "")
                        if body.topic_id == "aftersales_tech" and final_mode == "local_fallback":
                            hit_status = "unavailable"
                        elif any(k in ans for k in ("请补充", "请逐次", "请核对后重新填写", "请确认时长")):
                            hit_status = "clarify"
                        elif "以下为相关原文" in ans:
                            hit_status = "related"
                        elif any(k in ans for k in ("暂未收录", "未录入当前知识库", "制度检索边界说明")):
                            hit_status = "boundary_refusal"
                        elif "未在《管理制度汇编》中定位到" in ans or citations_count == 0:
                            hit_status = "miss"
                        else:
                            hit_status = "hit"
                    yield format_sse(ev, data)
            finally:
                storage.record_audit(
                    user_id=user.user_id,
                    user_name=user.name,
                    departments=user.departments,
                    topic_id=body.topic_id,
                    action=action,
                    status_code=200,
                    query=body.query,
                    engine_mode=final_mode,
                    hit_status=hit_status,
                    latency_ms=final_latency,
                )

        return StreamingResponse(
            _sse_generator(),
            media_type="text/event-stream; charset=utf-8",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
                "X-RateLimit-Remaining": str(remaining),
            },
        )

    @app.get("/api/sources/pages/{page}")
    async def handbook_page(page: int, user: AuthUser = Depends(get_current_active_user)) -> FileResponse:
        await require_current_edition()
        # Serve only the employee handbook page, never mount the raw document directory.
        path = cfg.project_root / "data" / "raw" / "policy_pages" / f"page_{page:02d}.png"
        if not 1 <= page <= 45 or not path.is_file():
            raise HTTPException(404, "该页扫描件暂未部署，请先查看条款文字。")
        return FileResponse(path, media_type="image/png", headers={"Cache-Control": "private, no-store"})

    @app.get("/api/bookmarks")
    async def list_bookmarks(user: AuthUser = Depends(get_current_active_user)):
        await require_current_edition()
        groups = storage.saved_sources(f"{user.auth_source}:{user.user_id}")
        return {"items": [{"refs": refs, "sources": retriever.lookup_clauses(refs, max_items=16)} for refs in groups]}

    @app.put("/api/bookmarks")
    async def save_bookmark(body: SavedSources, user: AuthUser = Depends(get_current_active_user)):
        if body.saved:
            await require_current_edition()
        if any(len(ref) > 40 or "," in ref or (body.saved and ref not in retriever.by_id) for ref in body.refs):
            raise HTTPException(422, "当前仅支持保存已收录的制度条款")
        storage.set_saved_sources(f"{user.auth_source}:{user.user_id}", body.refs, body.saved)
        return {"ok": True}

    @app.get("/api/sources/documents")
    async def list_source_documents(
        user: AuthUser = Depends(get_current_active_user),
    ) -> dict[str, Any]:
        _ = user
        await require_current_edition()
        return {"documents": retriever.list_documents()}

    @app.get("/api/sources/lookup")
    async def lookup_sources(
        q: str = Query(..., min_length=1, max_length=200),
        user: AuthUser = Depends(get_current_active_user),
    ) -> dict[str, Any]:
        _ = user
        await require_current_edition()
        refs = retriever.extract_clause_refs(q)
        items = retriever.lookup_clauses(refs, query_hint=q, max_items=6) if refs else []
        if not items:
            items = retriever.search(q, top_k=6)
        return {"items": items, "documents": retriever.list_documents()}

    @app.post("/api/feedback")
    async def submit_feedback(
        body: FeedbackRequest,
        user: AuthUser = Depends(get_current_active_user),
    ) -> dict[str, Any]:
        if body.topic_id not in user_topics(user):
            raise HTTPException(status_code=403, detail="该专题不在当前账号的权限范围内")
        record = storage.create_feedback(
            message_id=body.message_id,
            user_id=user.user_id,
            user_name=user.name,
            departments=user.departments,
            topic_id=body.topic_id,
            query=body.query,
            answer_excerpt=body.answer_excerpt,
            rating=body.rating,
            error_tag=body.error_tag,
            comment=body.comment,
        )
        return {"ok": True, "feedback": record}

    @app.get("/api/admin/feedback")
    async def admin_list_feedback(
        status: str | None = Query(default=None),
        rating: str | None = Query(default=None),
        offset: int = Query(default=0, ge=0),
        limit: int = Query(default=100, ge=1, le=100),
        admin_user: AuthUser = Depends(require_admin),
    ) -> dict[str, Any]:
        _ = admin_user
        return {
            "stats": storage.get_feedback_stats(),
            "items": storage.list_feedback(status=status, rating=rating, limit=limit, offset=offset),
        }

    @app.patch("/api/admin/feedback/{feedback_id}/resolve")
    async def admin_resolve_feedback(
        feedback_id: str,
        admin_user: AuthUser = Depends(require_admin),
    ) -> dict[str, Any]:
        updated = storage.resolve_feedback(feedback_id, resolved_by=admin_user.user_id)
        if updated is None:
            raise HTTPException(status_code=404, detail="未找到对应的反馈工单")
        return {"ok": True, "feedback": updated}

    @app.get("/api/admin/audit")
    async def admin_list_audit(
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        admin_user: AuthUser = Depends(require_admin),
    ) -> dict[str, Any]:
        _ = admin_user
        return {"items": storage.list_audit(limit=limit, offset=offset)}

    @app.get("/api/admin/kb-status")
    async def admin_kb_status(
        admin_user: AuthUser = Depends(require_admin),
    ) -> dict[str, Any]:
        _ = admin_user
        from datetime import datetime, timezone

        def _merge_tier_docs(folder: Path, tier_id: str, remote_info: dict[str, Any]) -> list[dict[str, Any]]:
            remote_by_name = {
                str(d.get("name") or ""): d
                for d in (remote_info.get("documents") or [])
                if d.get("name")
            }
            docs: list[dict[str, Any]] = []
            seen: set[str] = set()
            if folder.is_dir():
                for p in sorted(folder.glob("*.md")):
                    if not p.is_file():
                        continue
                    stat = p.stat()
                    text = p.read_text(encoding="utf-8")
                    rem = remote_by_name.get(p.name)
                    protected = is_protected_doc(tier_id, p.name)
                    seen.add(p.name)
                    docs.append(
                        {
                            "name": p.name,
                            "chars": len(text),
                            "lines": len(text.splitlines()),
                            "updated_at": datetime.fromtimestamp(stat.st_mtime, timezone.utc).strftime(
                                "%Y-%m-%d %H:%M UTC"
                            ),
                            "has_local": True,
                            "has_remote": rem is not None,
                            "remote_ready": int(rem.get("ready") or 0) if rem else 0,
                            "remote_segments": int(rem.get("segments") or 0) if rem else 0,
                            "remote_status": str(rem.get("status") or "") if rem else "",
                            "is_core": protected,
                            "deletable": not protected,
                        }
                    )
            for name, rem in sorted(remote_by_name.items()):
                if name in seen:
                    continue
                protected = is_protected_doc(tier_id, name)
                docs.append(
                    {
                        "name": name,
                        "chars": 0,
                        "lines": 0,
                        "updated_at": "",
                        "has_local": False,
                        "has_remote": True,
                        "remote_ready": int(rem.get("ready") or 0),
                        "remote_segments": int(rem.get("segments") or 0),
                        "remote_status": str(rem.get("status") or ""),
                        "is_core": protected,
                        "deletable": not protected,
                    }
                )
            docs.sort(key=lambda item: (not item["is_core"], item["name"]))
            return docs

        general, aftersales, (links, oa_status) = await asyncio.gather(
            monitor.status(refresh=True), monitor.status("aftersales_tech", refresh=True),
            forms.lookup(admin_user, refresh=True),
        )
        v1_docs = _merge_tier_docs(cfg.kb_markdown_path.parent, "general_policy", general)
        v2_docs = _merge_tier_docs(cfg.project_root / "data" / "kb_v2", "aftersales_tech", aftersales)
        return {
            "shared_key": cfg.shared_dify_key,
            "oa_ready": len(links),
            "oa_status": oa_status,
            "oa_total": len(OA_CARDS_CATALOG),
            "tiers": [
                {
                    "topic_id": "general_policy",
                    "name": TOPICS["general_policy"].name,
                    "badge": TOPICS["general_policy"].badge,
                    "status": "本地条款可查" if retriever.entries else "尚未加载条款",
                    "dify_configured": bool(cfg.dify_general_api_key),
                    "indexed_clauses": len(retriever.entries),
                    "documents": v1_docs,
                    "remote": general,
                },
                {
                    "topic_id": "aftersales_tech",
                    "name": TOPICS["aftersales_tech"].name,
                    "badge": TOPICS["aftersales_tech"].badge,
                    "status": ("专题密钥重复，已停用售后上游" if cfg.shared_dify_key else
                               "需验证远端索引与检索" if cfg.dify_aftersales_api_key else "等待接入售后资料"),
                    "dify_configured": bool(cfg.dify_key_for_topic("aftersales_tech")),
                    "indexed_clauses": 0,
                    "documents": v2_docs,
                    "remote": aftersales,
                },
            ]
        }

    @app.get("/api/admin/insights")
    async def admin_insights(
        limit: int = Query(default=10, ge=1, le=50),
        days: int = Query(default=0, ge=0, le=90),
        topic: Literal["", "general_policy", "aftersales_tech"] = "",
        admin_user: AuthUser = Depends(require_admin),
    ) -> dict[str, Any]:
        _ = admin_user
        return {
            "feedback_stats": storage.get_feedback_stats(),
            "insights": storage.get_query_insights(limit=limit, days=days, topic=topic),
        }

    @app.get("/api/admin/settings")
    async def admin_get_settings(
        admin_user: AuthUser = Depends(require_admin),
    ) -> dict[str, Any]:
        _ = admin_user
        return runtime_settings.admin_payload()

    @app.put("/api/admin/settings")
    async def admin_update_settings(
        body: AdminSettingsUpdate,
        admin_user: AuthUser = Depends(require_admin),
    ) -> dict[str, Any]:
        patch = body.model_dump(exclude_none=True)
        try:
            payload, changed = runtime_settings.update(
                patch,
                updated_by=f"{admin_user.name} ({admin_user.user_id})",
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        rate_limiter.set_max_requests(runtime_settings.rate_limit_per_minute())
        storage.record_audit(
            user_id=admin_user.user_id,
            user_name=admin_user.name,
            departments=admin_user.departments,
            topic_id="admin",
            action="admin_settings_update",
            status_code=200,
            query=",".join(changed) if changed else "no_change",
        )
        return {"ok": True, "changed": changed, **payload}

    @app.post("/api/admin/settings/reset")
    async def admin_reset_settings(
        admin_user: AuthUser = Depends(require_admin),
    ) -> dict[str, Any]:
        payload = runtime_settings.reset(updated_by=f"{admin_user.name} ({admin_user.user_id})")
        rate_limiter.set_max_requests(runtime_settings.rate_limit_per_minute())
        storage.record_audit(
            user_id=admin_user.user_id,
            user_name=admin_user.name,
            departments=admin_user.departments,
            topic_id="admin",
            action="admin_settings_reset",
            status_code=200,
            query="reset_defaults",
        )
        return {"ok": True, **payload}

    @app.get("/api/admin/directory/search")
    async def admin_directory_search(
        q: str = Query(default="", max_length=60),
        limit: int = Query(default=20, ge=1, le=50),
        admin_user: AuthUser = Depends(require_admin),
    ) -> dict[str, Any]:
        _ = admin_user
        if cfg.auth_mode == "dingtalk":
            items, note = await dingtalk_directory.search_users(q, limit=limit)
        else:
            items, note = mock_directory.search_users(q, limit=limit)
        bootstrap_set = set(cfg.admin_user_ids)
        active_admins = runtime_settings.admin_user_ids()
        for item in items:
            uid = item["user_id"]
            item["is_bootstrap_admin"] = uid in bootstrap_set
            item["is_admin"] = uid in active_admins
        return {"items": items, "note": note}

    @app.post("/api/admin/kb/approve-baseline")
    async def admin_approve_kb_baseline(
        admin_user: AuthUser = Depends(require_admin),
    ) -> dict[str, Any]:
        try:
            remote = await monitor.approve_baseline("general_policy")
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except (httpx.HTTPError, TimeoutError) as exc:
            raise HTTPException(
                status_code=502,
                detail=f"核验远端知识库失败，请确认服务器 Dify 运行正常（{type(exc).__name__}）",
            ) from exc
        retriever.reload()
        storage.record_audit(
            user_id=admin_user.user_id,
            user_name=admin_user.name,
            departments=admin_user.departments,
            topic_id="general_policy",
            action="admin_kb_baseline_reload",
            status_code=200,
            query=f"version={remote.get('version', '')} segments={remote.get('ready', 0)}/{remote.get('segments', 0)}",
        )
        return {"ok": True, "remote": remote}

    @app.delete("/api/admin/kb/documents")
    async def admin_delete_kb_document(
        tier: Literal["general_policy", "aftersales_tech"] = Query(...),
        name: str = Query(..., min_length=1, max_length=200),
        admin_user: AuthUser = Depends(require_admin),
    ) -> dict[str, Any]:
        operator = f"{admin_user.name} ({admin_user.user_id})"
        try:
            result = await delete_kb_document(cfg, tier, name)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except DocumentIngestError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except (httpx.HTTPError, TimeoutError) as exc:
            raise HTTPException(
                status_code=502,
                detail=f"删除远端 Dify 知识库文档失败（{type(exc).__name__}），本地文件未受影响，请检查内网 Dify 服务后重试",
            ) from exc

        storage.mark_doc_jobs_deleted(result["name"], tier, deleted_by=operator)

        baseline_reloaded = False
        baseline_message = ""
        if tier == "general_policy":
            retriever.reload()
            if "general_policy" in cfg.datasets:
                try:
                    await monitor.approve_baseline("general_policy")
                    baseline_reloaded = True
                except (ValueError, httpx.HTTPError, TimeoutError) as exc:
                    monitor.cache.pop("general_policy", None)
                    baseline_message = str(exc)
            else:
                monitor.sync_local_snapshot()
                baseline_reloaded = True
        else:
            monitor.cache.pop("aftersales_tech", None)

        storage.record_audit(
            user_id=admin_user.user_id,
            user_name=admin_user.name,
            departments=admin_user.departments,
            topic_id=tier,
            action="admin_doc_delete",
            status_code=200,
            query=(
                f"{result['name']} remote_deleted={result['deleted_remote_count']} "
                f"archived={int(result['archived_local'])} baseline_reloaded={int(baseline_reloaded)}"
            ),
        )
        return {
            "ok": True,
            "tier": tier,
            "name": result["name"],
            "deleted_remote_count": result["deleted_remote_count"],
            "archived_local": result["archived_local"],
            "baseline_reloaded": baseline_reloaded,
            "baseline_message": baseline_message,
        }

    @app.get("/api/admin/export/{kind}")
    async def admin_export_csv(
        kind: Literal["feedback", "audit", "insights"],
        status: str | None = Query(default=None),
        rating: str | None = Query(default=None),
        days: int = Query(default=7, ge=0, le=90),
        topic: Literal["", "general_policy", "aftersales_tech"] = "",
        admin_user: AuthUser = Depends(require_admin),
    ) -> Response:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M")
        if kind == "feedback":
            items = storage.export_feedback(status=status, rating=rating, limit=2000)
            headers = [
                "工单ID", "提交时间(UTC)", "员工姓名", "部门", "专题",
                "评价类型", "错误分类", "处理状态", "提问内容(脱敏)",
                "补充说明(脱敏)", "回答摘要(脱敏)", "处理时间(UTC)", "处理人",
            ]
            rows = [
                [
                    it["id"], it["created_at"], it["user_name"], it["departments"], it["topic_id"],
                    it["rating"], it["error_tag"], it["status"], it["query"],
                    it["comment"], it["answer_excerpt"], it["resolved_at"], it["resolved_by"],
                ]
                for it in items
            ]
        elif kind == "audit":
            items = storage.export_audit(limit=5000)
            headers = [
                "记录ID", "时间(UTC)", "员工姓名", "部门", "专题",
                "操作类型", "HTTP状态", "引擎模式", "命中结果", "耗时(ms)", "内容摘要(脱敏)",
            ]
            rows = [
                [
                    it["id"], it["created_at"], it["user_name"], it["departments"], it["topic_id"],
                    it["action"], it["status_code"], it["engine_mode"], it["hit_status"],
                    it["latency_ms"], it["query_masked"],
                ]
                for it in items
            ]
        else:
            ins = storage.get_query_insights(limit=50, days=days, topic=topic)
            headers = ["分类", "专题", "问题内容(脱敏)", "次数", "状态/最近时间"]
            rows = [
                ["汇总", topic or "全部", "总提问次数", ins["total_queries"], f"近{days}天" if days else "全部"],
                ["汇总", topic or "全部", "提问人数", ins["active_users"], f"平均耗时 {int(ins['avg_latency_ms'])} ms"],
                ["汇总", topic or "全部", "越权拦截次数", ins["cross_tier_denied_count"], ""],
            ]
            for q in ins["top_queries"]:
                rows.append(["常见提问", q["topic_id"], q["query_masked"], q["count"], q["last_hit_status"]])
            for q in ins["missed_or_refused_queries"]:
                rows.append(["盲区/待核实", q["topic_id"], q["query_masked"], q["count"], f"{q['hit_status']} ({q['created_at']})"])

        storage.record_audit(
            user_id=admin_user.user_id,
            user_name=admin_user.name,
            departments=admin_user.departments,
            topic_id="admin",
            action="admin_export_csv",
            status_code=200,
            query=f"export:{kind}",
        )
        return Response(
            content=_build_csv_bytes(headers, rows),
            media_type="text/csv; charset=utf-8",
            headers={
                "Cache-Control": "no-store",
                "Content-Disposition": f'attachment; filename="hxl_{kind}_{stamp}.csv"',
            },
        )

    def _hydrate_doc_job(job: dict[str, Any]) -> dict[str, Any]:
        out = dict(job)
        raw_preview = out.pop("chunks_preview_json", "[]")
        try:
            out["chunks_preview"] = json.loads(raw_preview) if isinstance(raw_preview, str) else list(raw_preview)
        except Exception:
            out["chunks_preview"] = []
        raw_overlap = out.pop("overlap_report_json", "{}")
        try:
            parsed_overlap = json.loads(raw_overlap) if isinstance(raw_overlap, str) else dict(raw_overlap)
            out["overlap_report"] = parsed_overlap if isinstance(parsed_overlap, dict) else {}
        except Exception:
            out["overlap_report"] = {}
        raw_drops = out.pop("drop_indices_json", "[]")
        try:
            parsed_drops = json.loads(raw_drops) if isinstance(raw_drops, str) else list(raw_drops)
            out["drop_block_indices"] = [int(i) for i in parsed_drops] if isinstance(parsed_drops, list) else []
        except Exception:
            out["drop_block_indices"] = []
        out["priority_mode"] = bool(out.get("priority_mode"))
        return out

    @app.get("/api/admin/docs/jobs")
    async def admin_list_doc_jobs(
        limit: int = Query(default=50, ge=1, le=200),
        admin_user: AuthUser = Depends(require_admin),
    ) -> dict[str, Any]:
        _ = admin_user
        general_docs, aftersales_docs = await asyncio.gather(
            list_existing_kb_docs(cfg, "general_policy"),
            list_existing_kb_docs(cfg, "aftersales_tech"),
        )
        return {
            "doc_types": list(DOC_TYPES),
            "tiers": [
                {
                    "tier_id": tid,
                    "label": TIER_LABELS[tid],
                    "dataset_configured": tid in cfg.datasets,
                }
                for tid in ("general_policy", "aftersales_tech")
            ],
            "existing_docs": {
                "general_policy": general_docs,
                "aftersales_tech": aftersales_docs,
            },
            "classifier_configured": bool(cfg.dify_classifier_api_key),
            "jobs": [_hydrate_doc_job(j) for j in storage.list_doc_jobs(limit=limit)],
        }

    @app.post("/api/admin/docs/upload")
    async def admin_upload_doc(
        request: Request,
        filename: str = Query(..., min_length=1, max_length=200),
        chunk_mode: Literal["auto", "heading"] = Query(default="auto"),
        admin_user: AuthUser = Depends(require_admin),
    ) -> dict[str, Any]:
        raw_bytes = await request.body()
        if len(raw_bytes) > MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail="文件超过 10 MB 大小上限，请拆分后再上传。")
        try:
            extracted = extract_document_text(filename, raw_bytes)
        except ScannedPdfError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except DocumentIngestError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        chunk_info = preview_chunks(extracted["content_text"], chunk_mode=chunk_mode)
        ai = await classify_document(cfg, extracted["filename"], extracted["content_text"])
        overlap = await analyze_content_overlap(
            cfg,
            extracted["content_text"],
            ai["ai_tier"],
            stored_name=extracted["stored_name"],
        )
        existing_pending = storage.find_pending_doc_job_by_stored_name(extracted["stored_name"])
        replaced_draft = False
        if existing_pending:
            job = storage.replace_pending_doc_job(
                str(existing_pending["id"]),
                filename=extracted["filename"],
                file_ext=extracted["file_ext"],
                file_size=extracted["file_size"],
                char_count=extracted["char_count"],
                page_count=extracted["page_count"],
                content_text=extracted["content_text"],
                chunk_mode=chunk_info["chunk_mode"],
                segment_count=chunk_info["segment_count"],
                chunks_preview_json=json.dumps(chunk_info["chunks_preview"], ensure_ascii=False),
                ai_doc_type=ai["ai_doc_type"],
                ai_tier=ai["ai_tier"],
                ai_summary=ai["ai_summary"],
                ai_reason=ai["ai_reason"],
                ai_confidence=ai["ai_confidence"],
                ai_source=ai["ai_source"],
                overlap_report_json=json.dumps(overlap, ensure_ascii=False),
                created_by=f"{admin_user.name} ({admin_user.user_id})",
            ) or {}
            replaced_draft = bool(job)
        if not replaced_draft:
            job = storage.create_doc_job(
                filename=extracted["filename"],
                stored_name=extracted["stored_name"],
                file_ext=extracted["file_ext"],
                file_size=extracted["file_size"],
                char_count=extracted["char_count"],
                page_count=extracted["page_count"],
                content_text=extracted["content_text"],
                chunk_mode=chunk_info["chunk_mode"],
                segment_count=chunk_info["segment_count"],
                chunks_preview_json=json.dumps(chunk_info["chunks_preview"], ensure_ascii=False),
                ai_doc_type=ai["ai_doc_type"],
                ai_tier=ai["ai_tier"],
                ai_summary=ai["ai_summary"],
                ai_reason=ai["ai_reason"],
                ai_confidence=ai["ai_confidence"],
                ai_source=ai["ai_source"],
                overlap_report_json=json.dumps(overlap, ensure_ascii=False),
                created_by=f"{admin_user.name} ({admin_user.user_id})",
            )
        storage.record_audit(
            user_id=admin_user.user_id,
            user_name=admin_user.name,
            departments=admin_user.departments,
            topic_id="admin",
            action="admin_doc_upload",
            status_code=200,
            query=(
                f"{extracted['filename']} -> ai:{ai['ai_doc_type']}/{ai['ai_tier']} "
                f"overlap:{overlap['overlap_level']}({overlap['overall_overlap_pct']}%)"
                f"{' [replaced_draft]' if replaced_draft else ''}"
            ),
        )
        return {"ok": True, "replaced_draft": replaced_draft, "job": _hydrate_doc_job(job)}

    @app.post("/api/admin/docs/jobs/{job_id}/preview")
    async def admin_preview_doc_job(
        job_id: str,
        body: DocPreviewRequest,
        admin_user: AuthUser = Depends(require_admin),
    ) -> dict[str, Any]:
        _ = admin_user
        job = storage.get_doc_job(job_id, include_content=True)
        if not job:
            raise HTTPException(status_code=404, detail="未找到对应的文档草稿")
        if job["status"] not in {"pending_review", "failed"}:
            raise HTTPException(status_code=409, detail="该文档已进入正式入库流程，无法修改预切分")
        target_tier = body.target_tier or job.get("final_tier") or job.get("ai_tier") or "general_policy"
        overlap = await analyze_content_overlap(
            cfg,
            job["content_text"],
            target_tier,
            stored_name=str(job["stored_name"]),
        )
        preview_text = job["content_text"]
        effective_drops: list[int] = []
        if body.dedup_mode != "keep_all":
            if body.drop_block_indices is not None:
                effective_drops = sorted({int(i) for i in body.drop_block_indices})
            elif body.dedup_mode == "drop_similar":
                effective_drops = sorted(
                    set(int(i) for i in (overlap.get("duplicate_para_indices") or []))
                    | set(int(i) for i in (overlap.get("semantic_para_indices") or []))
                )
            else:
                effective_drops = sorted({int(i) for i in (overlap.get("duplicate_para_indices") or [])})
            try:
                preview_text, _, _ = build_deduplicated_text(
                    job["content_text"],
                    overlap,
                    dedup_mode=body.dedup_mode,
                    drop_block_indices=effective_drops,
                )
            except DocumentIngestError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
        chunk_info = preview_chunks(preview_text, chunk_mode=body.chunk_mode)
        updated = storage.update_doc_job_preview(
            job_id,
            chunk_mode=chunk_info["chunk_mode"],
            segment_count=chunk_info["segment_count"],
            chunks_preview_json=json.dumps(chunk_info["chunks_preview"], ensure_ascii=False),
            final_tier=target_tier,
            dedup_mode=body.dedup_mode,
            drop_indices_json=json.dumps(effective_drops),
            overlap_report_json=json.dumps(overlap, ensure_ascii=False),
        )
        if not updated:
            raise HTTPException(status_code=409, detail="无法更新预切分状态")
        return {"ok": True, "job": _hydrate_doc_job(updated)}

    @app.post("/api/admin/docs/jobs/{job_id}/import")
    async def admin_import_doc_job(
        job_id: str,
        body: DocImportConfirmRequest,
        admin_user: AuthUser = Depends(require_admin),
    ) -> dict[str, Any]:
        job = storage.get_doc_job(job_id, include_content=True)
        if not job:
            raise HTTPException(status_code=404, detail="未找到对应的文档草稿")
        if job["status"] not in {"pending_review", "failed"}:
            raise HTTPException(status_code=409, detail="该文档已导入或正在索引中，请勿重复提交")
        operator = f"{admin_user.name} ({admin_user.user_id})"
        try:
            result = await import_job_to_kb(
                cfg,
                job,
                final_doc_type=body.final_doc_type,
                final_tier=body.final_tier,
                chunk_mode=body.chunk_mode,
                replace_existing=body.replace_existing,
                dedup_mode=body.dedup_mode,
                drop_block_indices=body.drop_block_indices,
                effective_date=body.effective_date,
                priority_mode=body.priority_mode,
                supersede_doc_name=body.supersede_doc_name,
            )
        except DocumentIngestError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except (httpx.HTTPError, TimeoutError) as exc:
            err_msg = f"推送至 Dify 知识库失败（{type(exc).__name__}），请检查内网 Dify 服务后重试"
            storage.update_doc_job_import(
                job_id,
                final_doc_type=body.final_doc_type,
                final_tier=body.final_tier,
                chunk_mode=body.chunk_mode,
                status="failed",
                error_message=err_msg,
                dedup_mode=body.dedup_mode,
                effective_date=body.effective_date.strip(),
                priority_mode=body.priority_mode,
                superseded_doc=body.supersede_doc_name.strip(),
                imported_by=operator,
            )
            raise HTTPException(status_code=502, detail=err_msg) from exc

        updated = storage.update_doc_job_import(
            job_id,
            final_doc_type=body.final_doc_type,
            final_tier=body.final_tier,
            chunk_mode=body.chunk_mode,
            status=result["status"],
            dify_document_id=result["dify_document_id"],
            dify_batch=result["dify_batch"],
            completed_segments=result["completed_segments"],
            total_segments=result["total_segments"],
            error_message="",
            dedup_mode=body.dedup_mode,
            effective_date=result.get("effective_date", ""),
            priority_mode=bool(result.get("priority_mode")),
            superseded_doc=result.get("superseded_doc", ""),
            dedup_dropped=int(result.get("dedup_dropped") or 0),
            imported_by=operator,
        )
        if body.final_tier == "general_policy":
            retriever.reload()
            if result.get("dify_document_id") == "local_mock":
                monitor.sync_local_snapshot()
        audit_extra = []
        if result.get("superseded_doc"):
            audit_extra.append(f"superseded={result['superseded_doc']}")
        if result.get("dedup_dropped"):
            audit_extra.append(f"dedup_dropped={result['dedup_dropped']}")
        if result.get("priority_mode"):
            audit_extra.append(f"priority={result.get('effective_date') or 'on'}")
        extra_str = (" " + " ".join(audit_extra)) if audit_extra else ""
        storage.record_audit(
            user_id=admin_user.user_id,
            user_name=admin_user.name,
            departments=admin_user.departments,
            topic_id=body.final_tier,
            action="admin_doc_import",
            status_code=200,
            query=f"{job['stored_name']} type={body.final_doc_type} status={result['status']}{extra_str}",
        )
        return {
            "ok": True,
            "job": _hydrate_doc_job(updated or job),
            "requires_baseline_reload": result["requires_baseline_reload"],
            "formula_reminder": result["formula_reminder"],
        }

    @app.post("/api/admin/docs/jobs/{job_id}/sync")
    async def admin_sync_doc_job(
        job_id: str,
        admin_user: AuthUser = Depends(require_admin),
    ) -> dict[str, Any]:
        _ = admin_user
        job = storage.get_doc_job(job_id, include_content=False)
        if not job:
            raise HTTPException(status_code=404, detail="未找到对应的入库任务")
        try:
            synced = await sync_dify_job_status(cfg, job)
        except (httpx.HTTPError, TimeoutError) as exc:
            raise HTTPException(
                status_code=502,
                detail=f"查询 Dify 索引进度失败（{type(exc).__name__}）",
            ) from exc
        updated = storage.update_doc_job_sync(
            job_id,
            status=synced["status"],
            completed_segments=synced["completed_segments"],
            total_segments=synced["total_segments"],
            error_message=synced["error_message"],
        )
        return {"ok": True, "job": _hydrate_doc_job(updated or job)}

    @app.delete("/api/admin/docs/jobs/{job_id}")
    async def admin_delete_doc_job(
        job_id: str,
        admin_user: AuthUser = Depends(require_admin),
    ) -> dict[str, Any]:
        job = storage.get_doc_job(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="未找到对应的文档草稿")
        if not storage.delete_doc_job(job_id):
            raise HTTPException(status_code=409, detail="已正式入库的台账记录不可删除，仅支持放弃待审核草稿")
        storage.record_audit(
            user_id=admin_user.user_id,
            user_name=admin_user.name,
            departments=admin_user.departments,
            topic_id="admin",
            action="admin_doc_discard",
            status_code=200,
            query=str(job["filename"]),
        )
        return {"ok": True}

    # Serve unified single-page Web Shell (F06) after all /api routes
    web_dir = Path(cfg.web_dir)
    if web_dir.is_dir():

        @app.get("/", include_in_schema=False)
        async def serve_index() -> FileResponse:
            return FileResponse(
                web_dir / "index.html",
                headers={
                    "Cache-Control": "no-store, no-cache, must-revalidate",
                    "Pragma": "no-cache",
                    "Expires": "0",
                },
            )

        app.mount("/", NoCacheStaticFiles(directory=str(web_dir)), name="web_static")

    return app


def __getattr__(name: str):
    """Only open the configured production store when the ASGI application is requested."""
    if name != "app":
        raise AttributeError(name)
    application = create_app()
    globals()["app"] = application
    return application
