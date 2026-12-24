"""Tests for Phase 2 Smart Document Ingestion (parsing, scanned-PDF guard, AI classify, manual confirm, Dify import)."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path
import shutil
import yaml

from docx import Document as DocxDocument
from fastapi.testclient import TestClient
from pypdf import PdfWriter

from gateway.app import create_app
from gateway.config import GatewaySettings, PROJECT_ROOT
import gateway.doc_ingest as doc_ingest_mod


def _make_client(tmp_path: Path, **overrides) -> TestClient:
    kb_dir = tmp_path / "data" / "kb_v1"
    kb_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(
        PROJECT_ROOT / "data" / "kb_v1" / "01_武汉华兴隆管理制度汇编_V1清洗版.md",
        kb_dir / "01_武汉华兴隆管理制度汇编_V1清洗版.md",
    )
    kwargs = dict(
        project_root=tmp_path,
        auth_mode="mock",
        session_secret="test-doc-ingest-secret-0123456789abcdef",
        db_path=tmp_path / "data" / "doc_ingest.db",
        kb_markdown_path=kb_dir / "01_武汉华兴隆管理制度汇编_V1清洗版.md",
        web_dir=PROJECT_ROOT / "web",
        admin_user_ids=("dev_admin",),
    )
    kwargs.update(overrides)
    return TestClient(create_app(GatewaySettings(**kwargs)))


def _login(client: TestClient, mock_user_id: str) -> dict[str, str]:
    resp = client.post("/api/auth/login", json={"mock_user_id": mock_user_id})
    assert resp.status_code == 200
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _make_docx_bytes() -> bytes:
    doc = DocxDocument()
    doc.add_heading("水源热泵机组冬季维保手册", level=1)
    doc.add_paragraph("本手册用于指导工程与售后人员开展水源热泵机组压缩机及水泵冬季防冻维保。")
    doc.add_heading("常见报警码排查", level=2)
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "报警码"
    table.cell(0, 1).text = "排查步骤"
    table.cell(1, 0).text = "E04 低水温报警"
    table.cell(1, 1).text = "检查循环水泵流量开关与防冻液浓度"
    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _make_blank_scanned_pdf_bytes() -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=595, height=842)
    buf = BytesIO()
    writer.write(buf)
    return buf.getvalue()


def test_doc_ingest_endpoints_require_admin_403(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    normal_hdr = _login(client, "emp_normal")
    assert client.get("/api/admin/docs/jobs", headers=normal_hdr).status_code == 403
    assert client.post(
        "/api/admin/docs/upload?filename=test.md",
        headers=normal_hdr,
        content="测试正文内容超过十个字".encode("utf-8"),
    ).status_code == 403
    assert client.post("/api/admin/docs/jobs/doc_123/preview", headers=normal_hdr, json={"chunk_mode": "heading"}).status_code == 403
    assert client.post(
        "/api/admin/docs/jobs/doc_123/import",
        headers=normal_hdr,
        json={"final_doc_type": "admin_notice", "final_tier": "general_policy"},
    ).status_code == 403
    assert client.post("/api/admin/docs/jobs/doc_123/sync", headers=normal_hdr).status_code == 403
    assert client.delete("/api/admin/docs/jobs/doc_123", headers=normal_hdr).status_code == 403


def test_docx_upload_preview_rechunk_and_scanned_pdf_rejection(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    admin_hdr = _login(client, "dev_admin")

    # Unsupported extension rejected
    bad_ext = client.post(
        "/api/admin/docs/upload?filename=virus.exe",
        headers=admin_hdr,
        content=b"MZ fake binary",
    )
    assert bad_ext.status_code == 400

    # Image-only / blank PDF rejected with 422
    scanned = client.post(
        "/api/admin/docs/upload?filename=scan.pdf",
        headers=admin_hdr,
        content=_make_blank_scanned_pdf_bytes(),
    )
    assert scanned.status_code == 422
    assert "扫描件" in scanned.json()["detail"]

    # Valid .docx with heading + table parsed, previewed, and heuristically classified
    up = client.post(
        "/api/admin/docs/upload?filename=热泵维保手册.docx&chunk_mode=auto",
        headers=admin_hdr,
        content=_make_docx_bytes(),
    )
    assert up.status_code == 200, up.text
    job = up.json()["job"]
    assert job["status"] == "pending_review"
    assert job["stored_name"] == "热泵维保手册.md"
    assert job["ai_doc_type"] in {"equipment_manual", "fault_case"}
    assert job["ai_tier"] == "aftersales_tech"
    assert job["segment_count"] >= 1
    assert any("E04" in c["excerpt"] for c in job["chunks_preview"])

    # Switch preview mode to heading
    rechunk = client.post(
        f"/api/admin/docs/jobs/{job['id']}/preview",
        headers=admin_hdr,
        json={"chunk_mode": "heading"},
    )
    assert rechunk.status_code == 200
    assert rechunk.json()["job"]["chunk_mode"] == "heading"

    # Discard draft succeeds
    deleted = client.delete(f"/api/admin/docs/jobs/{job['id']}", headers=admin_hdr)
    assert deleted.status_code == 200
    assert client.get("/api/admin/docs/jobs", headers=admin_hdr).json()["jobs"] == []


def test_dify_llm_classify_manual_override_import_and_sync(tmp_path: Path, monkeypatch) -> None:
    calls: list[tuple[str, str]] = []

    class FakeResp:
        def __init__(self, payload: dict, status_code: int = 200) -> None:
            self._payload = payload
            self.status_code = status_code

        def raise_for_status(self) -> None:
            if self.status_code >= 400:
                raise RuntimeError("http error")

        def json(self) -> dict:
            return self._payload

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs) -> None:
            _ = (args, kwargs)

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def post(self, url: str, **kwargs):
            calls.append(("POST", url))
            if url.endswith("/workflows/run"):
                return FakeResp(
                    {
                        "data": {
                            "outputs": {
                                "result": '{"doc_type":"admin_notice","suggested_tier":"general_policy","summary":"2027年春节放假与调休安排通知","reason":"包含春节放假调休及全员通知表述","confidence":"高"}'
                            }
                        }
                    }
                )
            if "/document/create-by-text" in url:
                return FakeResp(
                    {
                        "document": {"id": "dify_doc_001", "indexing_status": "indexing"},
                        "batch": "batch_001",
                    }
                )
            if "/update-by-text" in url:
                return FakeResp(
                    {
                        "document": {"id": "dify_doc_001", "indexing_status": "indexing"},
                        "batch": "batch_002",
                    }
                )
            if url.endswith("/retrieve"):
                return FakeResp({"records": []})
            raise AssertionError(f"Unexpected POST url: {url}")

        async def get(self, url: str, **kwargs):
            calls.append(("GET", url))
            if url.endswith("/documents"):
                return FakeResp({"data": [], "has_more": False})
            if "/indexing-status" in url:
                return FakeResp(
                    {
                        "data": [
                            {
                                "id": "dify_doc_001",
                                "indexing_status": "completed",
                                "completed_segments": 4,
                                "total_segments": 4,
                                "error": "",
                            }
                        ]
                    }
                )
            raise AssertionError(f"Unexpected GET url: {url}")

    monkeypatch.setattr(doc_ingest_mod.httpx, "AsyncClient", FakeAsyncClient)

    client = _make_client(
        tmp_path,
        dify_base_url="http://mock-dify.local/v1",
        dify_classifier_api_key="app-classifier-test-key",
        datasets={"general_policy": ("ds_gen_01", "dataset-gen-key")},
    )
    admin_hdr = _login(client, "dev_admin")

    # 1. Upload notice -> Dify classifier workflow returns admin_notice / general_policy
    md_bytes = "# 2027年春节放假通知\n\n全体员工：春节放假 8 天，请提前安排好工作交接与考勤打卡。".encode("utf-8")
    up = client.post(
        "/api/admin/docs/upload?filename=2027春节通知.md&chunk_mode=heading",
        headers=admin_hdr,
        content=md_bytes,
    )
    assert up.status_code == 200, up.text
    job = up.json()["job"]
    assert job["ai_source"] == "dify_llm"
    assert job["ai_doc_type"] == "admin_notice"
    assert job["ai_tier"] == "general_policy"
    assert job["ai_confidence"] == "高"

    # 2. Admin manually changes type to admin_policy and confirms import into V1
    imp = client.post(
        f"/api/admin/docs/jobs/{job['id']}/import",
        headers=admin_hdr,
        json={
            "final_doc_type": "admin_policy",
            "final_tier": "general_policy",
            "chunk_mode": "heading",
            "replace_existing": False,
        },
    )
    assert imp.status_code == 200, imp.text
    imp_data = imp.json()
    assert imp_data["job"]["status"] == "indexing"
    assert imp_data["job"]["final_doc_type"] == "admin_policy"
    assert imp_data["requires_baseline_reload"] is True
    assert imp_data["formula_reminder"] is True
    # Local .md synced cleanly into kb_v1 folder
    saved_md = tmp_path / "data" / "kb_v1" / "2027春节通知.md"
    assert saved_md.is_file()
    assert "文档类型：行政考勤制度" in saved_md.read_text(encoding="utf-8")

    # 3. Completed/indexing ledger record cannot be deleted
    assert client.delete(f"/api/admin/docs/jobs/{job['id']}", headers=admin_hdr).status_code == 409

    # 4. Sync indexing status transitions job -> completed (4/4 segments)
    sync = client.post(f"/api/admin/docs/jobs/{job['id']}/sync", headers=admin_hdr)
    assert sync.status_code == 200
    assert sync.json()["job"]["status"] == "completed"
    assert sync.json()["job"]["completed_segments"] == 4
    assert sync.json()["job"]["total_segments"] == 4

    # 5. Re-uploading same filename without replace_existing is blocked with 409
    up2 = client.post(
        "/api/admin/docs/upload?filename=2027春节通知.md",
        headers=admin_hdr,
        content=md_bytes,
    )
    job2_id = up2.json()["job"]["id"]
    dup = client.post(
        f"/api/admin/docs/jobs/{job2_id}/import",
        headers=admin_hdr,
        json={"final_doc_type": "admin_notice", "final_tier": "general_policy", "replace_existing": False},
    )
    assert dup.status_code == 409

    # 6. Importing with replace_existing=True succeeds cleanly
    rep = client.post(
        f"/api/admin/docs/jobs/{job2_id}/import",
        headers=admin_hdr,
        json={"final_doc_type": "admin_notice", "final_tier": "general_policy", "replace_existing": True},
    )
    assert rep.status_code == 200


def test_dify_classifier_workflow_dsl_valid() -> None:
    dsl_path = PROJECT_ROOT / "deploy" / "dify_nodes" / "hxl_doc_classifier_workflow.yml"
    assert dsl_path.is_file()
    data = yaml.safe_load(dsl_path.read_text(encoding="utf-8"))
    assert data["version"] == "0.7.0"
    assert data["app"]["mode"] == "workflow"
    nodes = {n["id"]: n for n in data["workflow"]["graph"]["nodes"]}
    assert set(nodes) == {"start", "llm_classify", "end"}
    assert nodes["llm_classify"]["data"]["model"]["name"] == "deepseek-flash"
    assert nodes["llm_classify"]["data"]["model"]["completion_params"]["thinking"] is False


def test_content_overlap_high_and_drop_duplicates_guard(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    admin_hdr = _login(client, "dev_admin")

    kb_text = (tmp_path / "data" / "kb_v1" / "01_武汉华兴隆管理制度汇编_V1清洗版.md").read_text(encoding="utf-8")
    copied_paras = [
        p.strip()
        for p in kb_text.split("\n\n")
        if len(p.strip()) >= 50 and not p.strip().startswith("#") and not p.strip().startswith(">")
    ][:4]
    assert len(copied_paras) == 4
    dup_doc = "# 单独抽出的公司考勤规章\n\n" + "\n\n".join(copied_paras)

    up = client.post(
        "/api/admin/docs/upload?filename=单独抽出的考勤规章.md&chunk_mode=auto",
        headers=admin_hdr,
        content=dup_doc.encode("utf-8"),
    )
    assert up.status_code == 200, up.text
    job = up.json()["job"]
    ov = job["overlap_report"]
    assert ov["overlap_level"] == "high"
    assert ov["overall_overlap_pct"] >= 65
    assert ov["duplicate_paragraphs"] >= 3
    assert ov["matched_docs"][0]["doc_name"] == "01_武汉华兴隆管理制度汇编_V1清洗版.md"
    assert ov["matched_docs"][0]["is_core"] is True
    assert len(ov["matched_pairs"]) >= 1

    # Pure duplicate with drop_duplicates leaves zero delta content -> rejected cleanly with 409
    prev = client.post(
        f"/api/admin/docs/jobs/{job['id']}/preview",
        headers=admin_hdr,
        json={"chunk_mode": "auto", "target_tier": "general_policy", "dedup_mode": "drop_duplicates"},
    )
    assert prev.status_code == 409
    assert "放弃草稿" in prev.json()["detail"]


def test_partial_overlap_dedup_delta_and_priority_header(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    admin_hdr = _login(client, "dev_admin")

    # Seed an existing policy document in V1 for crisp partial overlap + numeric diff verification
    old_policy = (
        "# 2025年外勤补贴与餐补办法\n\n"
        "第一条：员工赴武汉市外执行客户现场交付任务满 4 小时，可按规定申请外勤交通实报实销并提交发票。\n\n"
        "第二条：员工工作日加班至晚间 20:00 以后，可按每次 30元 标准申领加班餐补并附打卡记录。\n\n"
        "第三条：所有外勤与餐补单据须在次月 5 日前通过钉钉审批提交财务部复核。"
    )
    (tmp_path / "data" / "kb_v1" / "2025年外勤补贴办法.md").write_text(old_policy, encoding="utf-8")

    # Mixed document: 1 exact duplicate + 1 numeric revision (30元 -> 50元) + 2 brand-new clauses
    mixed_doc = (
        "# 2026年外勤与弹性考勤补充规定\n\n"
        "## 一、沿用条款\n\n"
        "第一条：员工赴武汉市外执行客户现场交付任务满 4 小时，可按规定申请外勤交通实报实销并提交发票。\n\n"
        "## 二、标准修订与新增\n\n"
        "第二条：员工工作日加班至晚间 20:00 以后，可按每次 50元 标准申领加班餐补并附打卡记录。\n\n"
        "第三条：研发与项目交付人员遇突发通宵抢修，经部门经理审批后次日可享受弹性错峰晚到两小时。\n\n"
        "第四条：极端暴雨或暴雪红色预警期间，公司将通过钉钉全局公告通知居家办公安排，当日不计迟到扣款。"
    )
    up = client.post(
        "/api/admin/docs/upload?filename=2026外勤与弹性考勤补充规定.md&chunk_mode=heading",
        headers=admin_hdr,
        content=mixed_doc.encode("utf-8"),
    )
    assert up.status_code == 200, up.text
    job = up.json()["job"]
    ov = job["overlap_report"]
    assert ov["overlap_level"] == "medium"
    assert ov["duplicate_paragraphs"] >= 1
    assert ov["delta_paragraphs"] >= 2
    assert any("数值/标准差异" in p["diff_hint"] for p in ov["matched_pairs"])

    # Preview deduplicated delta chunks
    prev = client.post(
        f"/api/admin/docs/jobs/{job['id']}/preview",
        headers=admin_hdr,
        json={"chunk_mode": "heading", "target_tier": "general_policy", "dedup_mode": "drop_duplicates"},
    )
    assert prev.status_code == 200, prev.text
    assert prev.json()["job"]["dedup_mode"] == "drop_duplicates"

    # Import with drop_duplicates + effective_date + priority_mode
    imp = client.post(
        f"/api/admin/docs/jobs/{job['id']}/import",
        headers=admin_hdr,
        json={
            "final_doc_type": "admin_policy",
            "final_tier": "general_policy",
            "chunk_mode": "heading",
            "dedup_mode": "drop_duplicates",
            "effective_date": "2026-12-23",
            "priority_mode": True,
        },
    )
    assert imp.status_code == 200, imp.text
    imp_job = imp.json()["job"]
    assert imp_job["dedup_dropped"] >= 1
    assert imp_job["effective_date"] == "2026-12-23"
    assert imp_job["priority_mode"] is True

    saved = (tmp_path / "data" / "kb_v1" / "2026外勤与弹性考勤补充规定.md").read_text(encoding="utf-8")
    assert "生效日期：2026-12-23" in saved
    assert "以本文件为准" in saved
    assert "弹性错峰晚到两小时" in saved
    assert "极端暴雨或暴雪红色预警" in saved
    # Exact duplicate paragraph was stripped cleanly
    assert "赴武汉市外执行客户现场交付任务满 4 小时" not in saved


def test_cross_name_supersede_deletes_old_dify_archives_local_and_semantic_hit(tmp_path: Path, monkeypatch) -> None:
    kb_v1 = tmp_path / "data" / "kb_v1"
    kb_v1.mkdir(parents=True, exist_ok=True)
    (kb_v1 / "2025年差旅报销标准.md").write_text(
        "# 2025年差旅报销标准\n\n员工出差一线城市住宿报销上限为每晚 400 元，二线城市为每晚 300 元。",
        encoding="utf-8",
    )

    events: list[tuple[str, str]] = []

    class FakeResp:
        def __init__(self, payload: dict | None = None, status_code: int = 200) -> None:
            self._payload = payload or {}
            self.status_code = status_code

        def raise_for_status(self) -> None:
            if self.status_code >= 400:
                raise RuntimeError(f"http {self.status_code}")

        def json(self) -> dict:
            return self._payload

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs) -> None:
            _ = (args, kwargs)

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def get(self, url: str, **kwargs):
            events.append(("GET", url))
            if url.endswith("/documents"):
                return FakeResp(
                    {
                        "data": [
                            {
                                "id": "dify_old_2025",
                                "name": "2025年差旅报销标准.md",
                                "enabled": True,
                                "archived": False,
                                "word_count": 50,
                            }
                        ],
                        "has_more": False,
                    }
                )
            raise AssertionError(f"Unexpected GET: {url}")

        async def post(self, url: str, **kwargs):
            events.append(("POST", url))
            if url.endswith("/retrieve"):
                return FakeResp(
                    {
                        "records": [
                            {
                                "score": 0.91,
                                "segment": {
                                    "content": "员工出差一线城市住宿报销上限为每晚 400 元，二线城市为每晚 300 元。",
                                    "document": {"id": "dify_old_2025", "name": "2025年差旅报销标准.md"},
                                },
                            }
                        ]
                    }
                )
            if "/document/create-by-text" in url:
                return FakeResp(
                    {
                        "document": {"id": "dify_new_2026", "indexing_status": "completed"},
                        "batch": "batch_2026",
                    }
                )
            raise AssertionError(f"Unexpected POST: {url}")

        async def delete(self, url: str, **kwargs):
            events.append(("DELETE", url))
            return FakeResp(status_code=204)

    monkeypatch.setattr(doc_ingest_mod.httpx, "AsyncClient", FakeAsyncClient)

    client = _make_client(
        tmp_path,
        dify_base_url="http://mock-dify.local/v1",
        datasets={"general_policy": ("ds_gen_01", "dataset-gen-key")},
    )
    admin_hdr = _login(client, "dev_admin")

    # 1. Existing docs listing marks core V1 handbook vs normal doc
    listing = client.get("/api/admin/docs/jobs", headers=admin_hdr).json()
    gen_docs = {d["name"]: d for d in listing["existing_docs"]["general_policy"]}
    assert gen_docs["01_武汉华兴隆管理制度汇编_V1清洗版.md"]["is_core"] is True
    assert gen_docs["2025年差旅报销标准.md"]["is_core"] is False
    assert gen_docs["2025年差旅报销标准.md"]["has_remote"] is True

    # 2. Upload paraphrased 2026 travel policy -> semantic hit surfaces 2025 doc
    new_travel = (
        "# 2026年差旅住宿与交通报销管理办法\n\n"
        "全体驻外及公出人员前往北上广深住宿费用限额调整为每日 550 元，其他省会城市调整为每日 380 元。"
    )
    up = client.post(
        "/api/admin/docs/upload?filename=2026年差旅报销标准.md",
        headers=admin_hdr,
        content=new_travel.encode("utf-8"),
    )
    assert up.status_code == 200, up.text
    job = up.json()["job"]
    ov = job["overlap_report"]
    assert ov["overlap_level"] in {"medium", "high"}
    assert any(d["doc_name"] == "2025年差旅报销标准.md" for d in ov["matched_docs"])

    # 3. Import new doc while superseding 2025 doc
    imp = client.post(
        f"/api/admin/docs/jobs/{job['id']}/import",
        headers=admin_hdr,
        json={
            "final_doc_type": "admin_policy",
            "final_tier": "general_policy",
            "chunk_mode": "auto",
            "effective_date": "2026-12-23",
            "priority_mode": True,
            "supersede_doc_name": "2025年差旅报销标准.md",
        },
    )
    assert imp.status_code == 200, imp.text
    assert imp.json()["job"]["superseded_doc"] == "2025年差旅报销标准.md"

    # Create happened BEFORE Delete of old doc in Dify
    create_idx = next(i for i, (m, u) in enumerate(events) if m == "POST" and "create-by-text" in u)
    delete_idx = next(i for i, (m, u) in enumerate(events) if m == "DELETE" and "dify_old_2025" in u)
    assert create_idx < delete_idx

    # New local file exists, old local file safely archived under .archived/
    assert (kb_v1 / "2026年差旅报销标准.md").is_file()
    assert not (kb_v1 / "2025年差旅报销标准.md").exists()
    archived = list((kb_v1 / ".archived").glob("2025年差旅报销标准_superseded_*.md"))
    assert len(archived) == 1


def _make_xlsx_bytes() -> bytes:
    from datetime import date
    from openpyxl import Workbook

    wb = Workbook()
    ws1 = wb.active
    ws1.title = "故障码清单"
    ws1.append(["报警码", "故障现象", "排查步骤", "生效日期"])
    ws1.append(["E04", "低水温报警", "检查循环水泵流量开关与防冻液浓度", date(2026, 12, 23)])
    ws1.append(["E09", "高压报警", "清洗冷凝器并核对冷却水阀开度", 100.0])

    ws2 = wb.create_sheet("备件清单")
    ws2.append(["压差开关 DN25"])
    ws2.append(["板式换热器密封垫"])

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _make_pptx_bytes() -> bytes:
    from pptx import Presentation
    from pptx.util import Inches

    prs = Presentation()
    s1 = prs.slides.add_slide(prs.slide_layouts[1])
    s1.shapes.title.text = "热泵冬季防冻巡检培训"
    tf = s1.placeholders[1].text_frame
    tf.text = "巡检人员每周检查防冻液冰点与伴热带状态"
    p2 = tf.add_paragraph()
    p2.text = "环境温度低于零度时保持水泵循环"
    p2.level = 1
    s1.notes_slide.notes_text_frame.text = "现场演示防冻液冰点仪读数方法"

    s2 = prs.slides.add_slide(prs.slide_layouts[5])
    s2.shapes.title.text = "常见报警处置"
    tbl = s2.shapes.add_table(2, 2, Inches(1), Inches(2), Inches(6), Inches(1.5)).table
    tbl.cell(0, 0).text = "报警码"
    tbl.cell(0, 1).text = "应急措施"
    tbl.cell(1, 0).text = "E12 过流"
    tbl.cell(1, 1).text = "停机断电检测压缩机绕组绝缘"

    buf = BytesIO()
    prs.save(buf)
    return buf.getvalue()


def test_xlsx_and_pptx_upload_parsing_and_error_guards(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    admin_hdr = _login(client, "dev_admin")

    # 1. Valid multi-sheet .xlsx
    up_xlsx = client.post(
        "/api/admin/docs/upload?filename=热泵故障码与备件表.xlsx&chunk_mode=heading",
        headers=admin_hdr,
        content=_make_xlsx_bytes(),
    )
    assert up_xlsx.status_code == 200, up_xlsx.text
    xjob = up_xlsx.json()["job"]
    assert xjob["file_ext"] == ".xlsx"
    assert xjob["stored_name"] == "热泵故障码与备件表.md"
    assert xjob["page_count"] == 2
    assert xjob["ai_tier"] == "aftersales_tech"
    joined_x = "\n".join(c["excerpt"] for c in xjob["chunks_preview"])
    assert "工作表：故障码清单" in joined_x
    assert "E04" in joined_x
    assert "2026-12-23" in joined_x
    assert "| 100 |" in joined_x
    assert "工作表：备件清单" in joined_x

    # 2. Valid multi-slide .pptx (titles + bullets + table + speaker notes)
    up_pptx = client.post(
        "/api/admin/docs/upload?filename=热泵防冻巡检培训.pptx&chunk_mode=heading",
        headers=admin_hdr,
        content=_make_pptx_bytes(),
    )
    assert up_pptx.status_code == 200, up_pptx.text
    pjob = up_pptx.json()["job"]
    assert pjob["file_ext"] == ".pptx"
    assert pjob["stored_name"] == "热泵防冻巡检培训.md"
    assert pjob["page_count"] == 2
    assert pjob["ai_tier"] == "aftersales_tech"
    joined_p = "\n".join(c["excerpt"] for c in pjob["chunks_preview"])
    assert "第 1 页：热泵冬季防冻巡检培训" in joined_p
    assert "演讲备注：现场演示防冻液冰点仪读数方法" in joined_p
    assert "E12 过流" in joined_p

    # 3. Corrupt .xlsx / .pptx and blank .pptx rejected cleanly with 400
    assert client.post(
        "/api/admin/docs/upload?filename=broken.xlsx",
        headers=admin_hdr,
        content=b"not a valid excel zip",
    ).status_code == 400
    assert client.post(
        "/api/admin/docs/upload?filename=broken.pptx",
        headers=admin_hdr,
        content=b"not a valid pptx zip",
    ).status_code == 400

    from pptx import Presentation

    blank_prs = Presentation()
    blank_prs.slides.add_slide(blank_prs.slide_layouts[6])
    blank_buf = BytesIO()
    blank_prs.save(blank_buf)
    blank_resp = client.post(
        "/api/admin/docs/upload?filename=only_images.pptx",
        headers=admin_hdr,
        content=blank_buf.getvalue(),
    )
    assert blank_resp.status_code == 400
    assert "纯图片" in blank_resp.json()["detail"]


def test_semantic_similar_selective_discard_keeps_revised_and_new_sections(tmp_path: Path, monkeypatch) -> None:
    class FakeResp:
        def __init__(self, payload: dict, status_code: int = 200) -> None:
            self._payload = payload
            self.status_code = status_code

        def raise_for_status(self) -> None:
            if self.status_code >= 400:
                raise RuntimeError(f"http {self.status_code}")

        def json(self) -> dict:
            return self._payload

    pushed_texts: list[str] = []

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs) -> None:
            _ = (args, kwargs)

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def get(self, url: str, **kwargs):
            if url.endswith("/documents"):
                return FakeResp({"data": [], "has_more": False})
            raise AssertionError(f"Unexpected GET: {url}")

        async def post(self, url: str, **kwargs):
            body = kwargs.get("json") or {}
            if url.endswith("/retrieve"):
                q = str(body.get("query") or "")
                if "滞后打卡" in q:
                    return FakeResp(
                        {
                            "records": [
                                {
                                    "score": 0.94,
                                    "segment": {
                                        "content": "员工迟到早退按公司考勤制度执行阶梯式处理并累计记录。",
                                        "document": {"id": "d1", "name": "01_武汉华兴隆管理制度汇编_V1清洗版.md"},
                                    },
                                }
                            ]
                        }
                    )
                if "餐补" in q:
                    return FakeResp(
                        {
                            "records": [
                                {
                                    "score": 0.89,
                                    "segment": {
                                        "content": "工作日加班至晚间可申请加班餐补每次 30元。",
                                        "document": {"id": "d2", "name": "旧版加班餐补通知.md"},
                                    },
                                }
                            ]
                        }
                    )
                return FakeResp({"records": [{"score": 0.15, "segment": {"content": "无关段落", "document": {"id": "d1", "name": "01_武汉华兴隆管理制度汇编_V1清洗版.md"}}}]})
            if "/document/create-by-text" in url:
                pushed_texts.append(str(body.get("text") or ""))
                return FakeResp({"document": {"id": "dify_sem_01", "indexing_status": "completed"}, "batch": "b_sem"})
            raise AssertionError(f"Unexpected POST: {url}")

    monkeypatch.setattr(doc_ingest_mod.httpx, "AsyncClient", FakeAsyncClient)

    client = _make_client(
        tmp_path,
        dify_base_url="http://mock-dify.local/v1",
        datasets={"general_policy": ("ds_gen_01", "dataset-gen-key")},
    )
    admin_hdr = _login(client, "dev_admin")

    mixed = (
        "# 2026综合行政补充手册\n\n"
        "## 一、考勤重述\n\n"
        "凡上班滞后打卡或提前离岗者，均依照企业考勤规程分段处置并纳入月度考勤统计。\n\n"
        "## 二、加班餐补修订\n\n"
        "员工工作日加班至晚间二十点后，加班餐补标准上调至每次 50元 凭发票申领。\n\n"
        "## 三、全新公务用车规范\n\n"
        "公司公务车辆实行钉钉提前预约与油卡一车一档管理，严禁私自外借或酒后驾驶。"
    )
    up = client.post(
        "/api/admin/docs/upload?filename=2026综合行政补充手册.md&chunk_mode=heading",
        headers=admin_hdr,
        content=mixed.encode("utf-8"),
    )
    assert up.status_code == 200, up.text
    job = up.json()["job"]
    ov = job["overlap_report"]
    assert ov["semantic_paragraphs"] == 2
    assert ov["delta_paragraphs"] == 1
    assert len(ov["flagged_items"]) == 2

    by_doc = {item["existing_doc"]: item for item in ov["flagged_items"]}
    rephrase_item = by_doc["01_武汉华兴隆管理制度汇编_V1清洗版.md"]
    revised_item = by_doc["旧版加班餐补通知.md"]
    assert rephrase_item["default_drop"] is True
    assert revised_item["has_num_diff"] is True
    assert revised_item["default_drop"] is False

    # Admin discards ONLY the rephrased duplicate (rephrase_item), keeping revised Section 2 + brand-new Section 3
    prev = client.post(
        f"/api/admin/docs/jobs/{job['id']}/preview",
        headers=admin_hdr,
        json={
            "chunk_mode": "heading",
            "target_tier": "general_policy",
            "dedup_mode": "custom_drop",
            "drop_block_indices": [rephrase_item["block_index"]],
        },
    )
    assert prev.status_code == 200, prev.text
    assert prev.json()["job"]["drop_block_indices"] == [rephrase_item["block_index"]]
    prev_text = "\n".join(c["excerpt"] for c in prev.json()["job"]["chunks_preview"])
    assert "滞后打卡" not in prev_text
    assert "考勤重述" not in prev_text
    assert "50元" in prev_text
    assert "公务车辆" in prev_text

    imp = client.post(
        f"/api/admin/docs/jobs/{job['id']}/import",
        headers=admin_hdr,
        json={
            "final_doc_type": "admin_policy",
            "final_tier": "general_policy",
            "chunk_mode": "heading",
            "dedup_mode": "custom_drop",
            "drop_block_indices": [rephrase_item["block_index"]],
            "effective_date": "2026-12-23",
            "priority_mode": True,
        },
    )
    assert imp.status_code == 200, imp.text
    assert imp.json()["job"]["dedup_dropped"] == 1
    assert len(pushed_texts) == 1
    assert "滞后打卡" not in pushed_texts[0]
    assert "考勤重述" not in pushed_texts[0]
    assert "50元" in pushed_texts[0]
    assert "公务车辆" in pushed_texts[0]


def test_library_hot_reload_draft_dedup_diff_metric_and_vendor_sdk(tmp_path: Path) -> None:
    # 1. Verify _extract_diff_hint ignores [p.34] & 6.2.6.10 while catching real business units
    no_false = doc_ingest_mod._extract_diff_hint(
        "为使公司车辆管理合理化、规范化制定本制度。",
        "[p.34] **6.2.6.10** 擅自使用公司机动车辆。",
        0.86,
    )
    assert not no_false.startswith("数值/标准差异")
    real_diff = doc_ingest_mod._extract_diff_hint(
        "员工加班至晚间可领加班餐补 50 元。",
        "[p.12] **4.1.2** 员工加班至晚间可领加班餐补 30元。",
        0.89,
    )
    assert real_diff.startswith("数值/标准差异")
    assert "30元" in real_diff and "50元" in real_diff

    client = _make_client(tmp_path)
    admin_hdr = _login(client, "dev_admin")

    # 2. Re-uploading same filename while pending replaces draft in-place (no duplicate cards)
    v1_body = "# 公司车辆使用管理制度\n\n## 一、用车申请\n\n员工因公使用公务车辆须提前通过钉钉提交用车审批，严禁酒后驾驶或私自外借。".encode("utf-8")
    first = client.post(
        "/api/admin/docs/upload?filename=公司车辆使用管理制度.md",
        headers=admin_hdr,
        content=v1_body,
    )
    assert first.status_code == 200
    assert first.json()["replaced_draft"] is False
    first_id = first.json()["job"]["id"]

    second = client.post(
        "/api/admin/docs/upload?filename=公司车辆使用管理制度.md",
        headers=admin_hdr,
        content=v1_body + "\n\n## 二、违章责任\n\n驾驶人因个人原因产生交通违章罚款由本人承担。".encode("utf-8"),
    )
    assert second.status_code == 200
    assert second.json()["replaced_draft"] is True
    assert second.json()["job"]["id"] == first_id
    pending_jobs = client.get("/api/admin/docs/jobs", headers=admin_hdr).json()["jobs"]
    assert len(pending_jobs) == 1

    # 3. Importing into V1 immediately hot-reloads LocalPolicyRetriever so 「制度文库」 finds it
    imp = client.post(
        f"/api/admin/docs/jobs/{first_id}/import",
        headers=admin_hdr,
        json={"final_doc_type": "admin_policy", "final_tier": "general_policy", "chunk_mode": "heading"},
    )
    assert imp.status_code == 200, imp.text

    emp_hdr = _login(client, "emp_normal")
    docs_resp = client.get("/api/sources/documents", headers=emp_hdr)
    assert docs_resp.status_code == 200
    titles = [d["title"] for d in docs_resp.json()["documents"]]
    assert "管理制度汇编" in titles
    assert "公司车辆使用管理制度" in titles

    lookup = client.get("/api/sources/lookup?q=交通违章罚款", headers=emp_hdr)
    assert lookup.status_code == 200
    items = lookup.json()["items"]
    assert any(it["clause_id"] == "《公司车辆使用管理制度》" and "交通违章罚款" in it["snippet"] for it in items)

    # 4. Bundled DingTalk JSAPI exists and serves with long cache header
    sdk = client.get("/vendor/dingtalk.open.js")
    assert sdk.status_code == 200
    assert "max-age=86400" in sdk.headers.get("cache-control", "")
    assert "requestAuthCode" in sdk.text


def test_delete_kb_document_local_v1_v2_and_protection(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    admin_hdr = _login(client, "dev_admin")
    emp_hdr = _login(client, "emp_normal")

    # 1. Non-admin forbidden
    assert (
        client.delete(
            "/api/admin/kb/documents?tier=general_policy&name=任意.md",
            headers=emp_hdr,
        ).status_code
        == 403
    )

    # 2. Core V1 docs are strictly protected, and kb-status exposes is_core/deletable
    kb_v1 = tmp_path / "data" / "kb_v1"
    (kb_v1 / "04_F08校对与撞号映射报告.md").write_text("# 校对报告\n", encoding="utf-8")
    for protected_name in (
        "01_武汉华兴隆管理制度汇编_V1清洗版.md",
        "02_跨章联动规则矩阵.md",
        "03_未入库外部制度边界声明.md",
        "04_F08校对与撞号映射报告.md",
    ):
        resp = client.delete(
            f"/api/admin/kb/documents?tier=general_policy&name={protected_name}",
            headers=admin_hdr,
        )
        assert resp.status_code == 409, resp.text
    assert (kb_v1 / "01_武汉华兴隆管理制度汇编_V1清洗版.md").is_file()
    assert (kb_v1 / "04_F08校对与撞号映射报告.md").is_file()

    # Path traversal & missing doc checks
    assert (
        client.delete(
            "/api/admin/kb/documents?tier=general_policy&name=../secret.md",
            headers=admin_hdr,
        ).status_code
        == 409
    )
    assert (
        client.delete(
            "/api/admin/kb/documents?tier=general_policy&name=不存在的制度.md",
            headers=admin_hdr,
        ).status_code
        == 404
    )

    # 3. Upload & import a supplemental V1 doc + a V2 doc
    up_v1 = client.post(
        "/api/admin/docs/upload?filename=临时车辆补贴通知.md",
        headers=admin_hdr,
        content="# 临时车辆补贴通知\n\n员工因公使用私车按每公里 1.5 元补贴油费，需附行程截图审批。".encode("utf-8"),
    )
    assert up_v1.status_code == 200
    v1_job_id = up_v1.json()["job"]["id"]
    imp_v1 = client.post(
        f"/api/admin/docs/jobs/{v1_job_id}/import",
        headers=admin_hdr,
        json={"final_doc_type": "admin_notice", "final_tier": "general_policy", "chunk_mode": "auto"},
    )
    assert imp_v1.status_code == 200

    up_v2 = client.post(
        "/api/admin/docs/upload?filename=热泵冬季防冻巡检.md",
        headers=admin_hdr,
        content="# 热泵冬季防冻巡检\n\n环境温度低于 2℃ 时须开启循环泵防冻联动模式，排查 E04 报警。".encode("utf-8"),
    )
    assert up_v2.status_code == 200
    v2_job_id = up_v2.json()["job"]["id"]
    imp_v2 = client.post(
        f"/api/admin/docs/jobs/{v2_job_id}/import",
        headers=admin_hdr,
        json={"final_doc_type": "operation_sop", "final_tier": "aftersales_tech", "chunk_mode": "auto"},
    )
    assert imp_v2.status_code == 200

    # Verify kb-status marks core vs deletable cleanly
    kb_st = client.get("/api/admin/kb-status", headers=admin_hdr).json()
    v1_by_name = {d["name"]: d for d in kb_st["tiers"][0]["documents"]}
    assert v1_by_name["01_武汉华兴隆管理制度汇编_V1清洗版.md"]["is_core"] is True
    assert v1_by_name["01_武汉华兴隆管理制度汇编_V1清洗版.md"]["deletable"] is False
    assert v1_by_name["临时车辆补贴通知.md"]["is_core"] is False
    assert v1_by_name["临时车辆补贴通知.md"]["deletable"] is True

    # Confirm V1 doc appears in library before deletion
    assert any(
        d["title"] == "临时车辆补贴通知"
        for d in client.get("/api/sources/documents", headers=emp_hdr).json()["documents"]
    )

    # 4. Delete V1 supplemental doc -> archived locally, dropped from library, ledger marked deleted
    del_v1 = client.delete(
        "/api/admin/kb/documents?tier=general_policy&name=临时车辆补贴通知.md",
        headers=admin_hdr,
    )
    assert del_v1.status_code == 200, del_v1.text
    del_v1_body = del_v1.json()
    assert del_v1_body["archived_local"] is True
    assert del_v1_body["baseline_reloaded"] is True
    assert not (kb_v1 / "临时车辆补贴通知.md").exists()
    archived_v1 = list((kb_v1 / ".archived").glob("临时车辆补贴通知_deleted_*.md"))
    assert len(archived_v1) == 1

    # Library stays 200 OK and no longer lists or searches the deleted doc
    docs_after = client.get("/api/sources/documents", headers=emp_hdr)
    assert docs_after.status_code == 200
    assert all(d["title"] != "临时车辆补贴通知" for d in docs_after.json()["documents"])

    # Ledger updated to deleted & audit recorded
    jobs_after = {j["id"]: j for j in client.get("/api/admin/docs/jobs", headers=admin_hdr).json()["jobs"]}
    assert jobs_after[v1_job_id]["status"] == "deleted"
    assert "删除并归档" in jobs_after[v1_job_id]["error_message"]

    audits = client.get("/api/admin/audit?limit=10", headers=admin_hdr).json()["items"]
    assert any(a["action"] == "admin_doc_delete" and "临时车辆补贴通知.md" in a["query_masked"] for a in audits)

    # 5. Delete V2 doc cleanly
    del_v2 = client.delete(
        "/api/admin/kb/documents?tier=aftersales_tech&name=热泵冬季防冻巡检.md",
        headers=admin_hdr,
    )
    assert del_v2.status_code == 200, del_v2.text
    kb_v2 = tmp_path / "data" / "kb_v2"
    assert not (kb_v2 / "热泵冬季防冻巡检.md").exists()
    assert len(list((kb_v2 / ".archived").glob("热泵冬季防冻巡检_deleted_*.md"))) == 1


def test_delete_kb_document_remote_dify_atomicity_and_auto_baseline(tmp_path: Path, monkeypatch) -> None:
    import httpx
    import gateway.kb_status as kb_status_mod

    client = _make_client(
        tmp_path,
        dify_base_url="http://mock-dify.local/v1",
        datasets={"general_policy": ("ds-v1-test", "dataset-key-v1")},
    )
    admin_hdr = _login(client, "dev_admin")
    kb_v1 = tmp_path / "data" / "kb_v1"
    extra_file = kb_v1 / "公车补充说明.md"
    extra_file.write_text("# 公车补充说明\n\n公务车归还后须登记公里数与剩余油量。\n", encoding="utf-8")

    core_sample = (kb_v1 / "01_武汉华兴隆管理制度汇编_V1清洗版.md").read_text(encoding="utf-8")[:120]
    remote_docs = {
        "doc-core": {
            "id": "doc-core",
            "name": "01_武汉华兴隆管理制度汇编_V1清洗版.md",
            "indexing_status": "completed",
            "enabled": True,
            "archived": False,
            "segments": [{"id": "s1", "position": 1, "content": core_sample, "enabled": True, "status": "completed"}],
        },
        "doc-extra": {
            "id": "doc-extra",
            "name": "公车补充说明.md",
            "indexing_status": "completed",
            "enabled": True,
            "archived": False,
            "segments": [{"id": "s2", "position": 1, "content": "公务车归还后须登记公里数与剩余油量。", "enabled": True, "status": "completed"}],
        },
    }
    fail_delete = {"flag": True}
    deleted_ids: list[str] = []

    class FakeDifyClient:
        def __init__(self, *args, **kwargs):
            self.base_url = str(kwargs.get("base_url") or "")

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, params=None):
            full = f"{self.base_url}{url}"
            if full.endswith("/documents") or url == "documents":
                data = [
                    {k: v for k, v in d.items() if k != "segments"}
                    for d in remote_docs.values()
                ]
                return httpx.Response(200, json={"data": data, "has_more": False, "total": len(data)}, request=httpx.Request("GET", "http://fake"))
            if "/segments" in full:
                for did, doc in remote_docs.items():
                    if did in full:
                        segs = doc["segments"]
                        return httpx.Response(200, json={"data": segs, "has_more": False, "total": len(segs)}, request=httpx.Request("GET", "http://fake"))
            return httpx.Response(404, request=httpx.Request("GET", "http://fake"))

        async def delete(self, url):
            if fail_delete["flag"]:
                return httpx.Response(500, text="dify error", request=httpx.Request("DELETE", "http://fake"))
            did = url.rstrip("/").split("/")[-1]
            deleted_ids.append(did)
            remote_docs.pop(did, None)
            return httpx.Response(204, request=httpx.Request("DELETE", "http://fake"))

    monkeypatch.setattr(doc_ingest_mod.httpx, "AsyncClient", FakeDifyClient)
    monkeypatch.setattr(kb_status_mod.httpx, "AsyncClient", FakeDifyClient)

    # 1. Remote delete failure (500 -> 502) must NOT touch local file
    failed = client.delete(
        "/api/admin/kb/documents?tier=general_policy&name=公车补充说明.md",
        headers=admin_hdr,
    )
    assert failed.status_code == 502
    assert extra_file.is_file()

    # 2. Remote delete succeeds -> Dify doc removed, local file archived, V1 baseline auto-refreshed
    fail_delete["flag"] = False
    ok = client.delete(
        "/api/admin/kb/documents?tier=general_policy&name=公车补充说明.md",
        headers=admin_hdr,
    )
    assert ok.status_code == 200, ok.text
    body = ok.json()
    assert body["deleted_remote_count"] == 1
    assert body["archived_local"] is True
    assert body["baseline_reloaded"] is True
    assert deleted_ids == ["doc-extra"]
    assert not extra_file.exists()
    assert (kb_v1 / "approved_version.json").is_file()
    baseline_text = (kb_v1 / "approved_version.json").read_text(encoding="utf-8")
    assert "公车补充说明.md" not in baseline_text
    assert "01_武汉华兴隆管理制度汇编_V1清洗版.md" in baseline_text
