"""Gateway configuration, two-tier topic registry, OA card catalog, and log masking."""

from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path
import re
from typing import Any
from urllib.parse import urlsplit


PROJECT_ROOT = Path(__file__).resolve().parents[2]
_PHONE_RE = re.compile(r"(?<!\d)(1[3-9]\d)\d{4}(\d{4})(?!\d)")
_ID_CARD_RE = re.compile(r"(?<!\d)([1-9]\d{5})\d{8}(\d{3}[\dXx])(?!\d)")


def load_dotenv_file(path: Path) -> dict[str, str]:
    """Parse a simple KEY=VALUE .env file using stdlib only."""
    parsed: dict[str, str] = {}
    if not path.is_file():
        return parsed
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and ((val[0] == val[-1] == '"') or (val[0] == val[-1] == "'")):
            val = val[1:-1]
        if key:
            parsed[key] = val
    return parsed


def mask_sensitive_text(text: str) -> str:
    """Mask mobile phone numbers (138****5678) and 18-digit ID card numbers in logs."""
    if not text:
        return text
    masked = _PHONE_RE.sub(r"\1****\2", text)
    masked = _ID_CARD_RE.sub(r"\1********\2", masked)
    masked = re.sub(r"((?:底薪|薪资|月薪|工资|收入|年薪)\s*(?:是|为|约|[:：])?\s*)\d+(?:\.\d+)?[万千kK]?", r"\1***", masked)
    masked = re.sub(r"(?<![\d*])\d+(?:\.\d+)?(?=\s*(?:万元|元|块钱))", "***", masked)
    masked = re.sub(r"\d+(?:\.\d+)?(?=\s*[÷/]\s*21\.75)", "***", masked)
    if re.fullmatch(r"\s*\d{3,9}(?:\.\d+)?\s*", masked):
        return "***"
    return masked


@dataclass(frozen=True)
class TopicSpec:
    """Two-tier knowledge base access specification (F05)."""

    topic_id: str
    name: str
    badge: str
    tier: str  # "general" | "aftersales"
    description: str
    allowed_departments: tuple[str, ...] | None  # None means all active employees
    sample_questions: tuple[str, ...]


TOPICS: dict[str, TopicSpec] = {
    "general_policy": TopicSpec(
        topic_id="general_policy",
        name="企业管理制度与考勤",
        badge="全员公开",
        tier="general",
        description="覆盖《管理制度汇编》（45页）考勤、休假、加班、奖惩与合规护栏核算",
        allowed_departments=None,
        sample_questions=(
            "我本月迟到20分钟、45分钟和3.5小时各1次，底薪4350元，入职2年但社会工龄11年，扣多少钱、年假几天？",
            "周末加班 4 小时按 25 元/小时算合法吗？还能申请补休吗？",
            "我在网上听说年终奖有计算公式，病假超 30 天会影响年终奖吗？",
        ),
    ),
    "aftersales_tech": TopicSpec(
        topic_id="aftersales_tech",
        name="售后维保与工程运维库",
        badge="部门专属",
        tier="aftersales",
        description="限定售后维保部、工程部、技术研发部等授权人员访问的设备维修手册与现场 SOP",
        allowed_departments=(
            "售后维保部",
            "售后部",
            "维保部",
            "工程部",
            "工程一部",
            "工程二部",
            "工程三部",
            "技术部",
            "技术研发部",
        ),
        sample_questions=(
            "水（地）源热泵机组冬季低水温报警的现场排查步骤是什么？",
            "质保期内突发应急维保的现场派单与备件领用流程是什么？",
        ),
    ),
}


OA_CARDS_CATALOG: tuple[dict[str, Any], ...] = (
    {
        "card_id": "oa_special_attendance",
        "title": "特殊考勤说明单",
        "tag": "钉钉 OA 快捷直达",
        "approval_chain": "本人提交 → 部门负责人审批 → 行政人事部复核",
        "notice": "适用于迟到/漏卡/异常打卡情况说明（每月补登上限 3 次，须于次日内提交）",
        "keywords": ("迟到", "早退", "漏卡", "旷工", "打卡", "补卡", "扣款"),
    },
    {
        "card_id": "oa_annual_leave",
        "title": "带薪年假申请单",
        "tag": "钉钉 OA 快捷直达",
        "approval_chain": "提前 7 天提交 → 部门负责人 → 行政人事/管理层",
        "notice": "年假原则上不可跨年使用；社会累计工龄证明材料可一并附于附件区",
        "keywords": ("年假", "年休假"),
    },
    {
        "card_id": "oa_leave_general",
        "title": "请假审批单（病假/事假/婚产护理丧假）",
        "tag": "钉钉 OA 快捷直达",
        "approval_chain": "3 天以内部门负责人审批；≥3 天报总经理审批（病假须附三甲医院证明）",
        "notice": "事假须提前 1 天申报；病假须上传武汉市三甲医院有效诊断证明及公章照片",
        "keywords": ("事假", "病假", "婚假", "产假", "陪产假", "护理假", "丧假", "请假"),
    },
    {
        "card_id": "oa_overtime",
        "title": "加班事前申报单",
        "tag": "钉钉 OA 快捷直达",
        "approval_chain": "加班前提交 → 部门主管签字 → 行政人事部审核",
        "notice": "未提前在钉钉申报获批的延长工作时间，不计为有效加班",
        "keywords": ("加班", "补休"),
    },
    {
        "card_id": "oa_business_trip",
        "title": "出差审批单",
        "tag": "钉钉 OA 快捷直达",
        "approval_chain": "部门负责人批准（涉及 3~5 天及以上需报总经理复核）",
        "notice": "须在出差前提交审批；超期未批按事假处理，连续超 3 天按旷工处理",
        "keywords": ("出差", "差旅"),
    },
    {
        "card_id": "oa_disciplinary_appeal",
        "title": "考勤与违纪申诉单",
        "tag": "钉钉 OA 快捷直达",
        "approval_chain": "收到通知 7 个工作日内书面提交 → 行政人事部核查",
        "notice": "可附书面说明、考勤记录截图或证明材料申请复核",
        "keywords": ("书面警告", "严重警告", "记过", "处分", "申诉"),
    },
)


@dataclass
class GatewaySettings:
    """Runtime settings for the FastAPI SSO & two-tier proxy gateway."""

    project_root: Path = PROJECT_ROOT
    auth_mode: str = "mock"
    production: bool = False
    session_secret: str = "dev-local-hxl-secret-change-in-prod"
    token_ttl_seconds: int = 300
    rate_limit_per_minute: int = 30
    db_path: Path = PROJECT_ROOT / "data" / "gateway.db"
    kb_markdown_path: Path = PROJECT_ROOT / "data" / "kb_v1" / "01_武汉华兴隆管理制度汇编_V1清洗版.md"
    web_dir: Path = PROJECT_ROOT / "web"
    dify_base_url: str = "http://localhost:8080/v1"
    dify_general_api_key: str = ""
    dify_aftersales_api_key: str = ""
    dify_classifier_api_key: str = ""
    dify_fallback_on_error: bool = True
    dingtalk_corp_id: str = ""
    dingtalk_agent_id: str = ""
    dingtalk_app_key: str = ""
    dingtalk_app_secret: str = ""
    admin_user_ids: tuple[str, ...] = ("dev_admin",)
    oa_links: dict[str, str] = field(default_factory=dict)
    oa_processes: dict[str, str] = field(default_factory=dict, repr=False)
    datasets: dict[str, tuple[str, str]] = field(default_factory=dict, repr=False)

    @classmethod
    def from_env(cls, project_root: Path | None = None) -> "GatewaySettings":
        root = (project_root or PROJECT_ROOT).resolve()
        file_env = load_dotenv_file(root / ".env")

        def _get(name: str, default: str = "") -> str:
            return os.environ.get(name, file_env.get(name, default))

        ttl = int(_get("TOKEN_TTL_SECONDS", "300") or "300")
        ttl = max(30, min(ttl, 300))  # F04 spec: short-lived token <= 5 min
        rate_limit = max(1, int(_get("RATE_LIMIT_PER_MINUTE", "30") or "30"))
        db_raw = _get("GATEWAY_DB_PATH", "data/gateway.db")
        db_path = Path(db_raw) if Path(db_raw).is_absolute() else (root / db_raw)
        admin_ids = tuple(
            item.strip()
            for item in _get("ADMIN_USER_IDS", "dev_admin").split(",")
            if item.strip()
        )
        links = {}
        for card in OA_CARDS_CATALOG:
            key = card["card_id"]
            link = _get(key.upper() + "_URL", "").strip()
            parts = urlsplit(link)
            if parts.scheme in {"https", "dingtalk"} and parts.hostname:
                links[key] = link
        processes = {}
        for key in ("leave_half", "leave_short", "leave_long", "oa_overtime",
                    "oa_business_trip", "oa_special_attendance", "oa_disciplinary_appeal"):
            code = _get("DINGTALK_" + key.upper() + "_PROCESS_CODE", "").strip()
            if code:
                processes[key] = code
        datasets = {}
        for topic, prefix in [("general_policy","DIFY_GENERAL"), ("aftersales_tech","DIFY_AFTERSALES")]:
            dataset = _get(prefix + "_DATASET_ID").strip()
            token = _get(prefix + "_DATASET_KEY").strip()
            if dataset and token:
                datasets[topic] = (dataset, token)
        return cls(
            datasets=datasets,
            oa_links=links,
            oa_processes=processes,
            project_root=root,
            production=_get("GATEWAY_ENV").strip().lower() == "production",
            auth_mode=_get("AUTH_MODE", "mock").strip().lower() or "mock",
            session_secret=_get("SESSION_SECRET", "dev-local-hxl-secret-change-in-prod"),
            token_ttl_seconds=ttl,
            rate_limit_per_minute=rate_limit,
            db_path=db_path,
            kb_markdown_path=root / "data" / "kb_v1" / "01_武汉华兴隆管理制度汇编_V1清洗版.md",
            web_dir=root / "web",
            dify_base_url=_get("DIFY_BASE_URL", "http://localhost:8080/v1").rstrip("/"),
            dify_general_api_key=_get("DIFY_GENERAL_API_KEY", "").strip(),
            dify_aftersales_api_key=_get("DIFY_AFTERSALES_API_KEY", "").strip(),
            dify_classifier_api_key=_get("DIFY_CLASSIFIER_API_KEY", "").strip(),
            dify_fallback_on_error=_get("DIFY_FALLBACK_ON_ERROR", "true").strip().lower()
            in {"1", "true", "yes", "on"},
            dingtalk_corp_id=_get("DINGTALK_CORP_ID", "").strip(),
            dingtalk_agent_id=_get("DINGTALK_AGENT_ID", "").strip(),
            dingtalk_app_key=_get("DINGTALK_APP_KEY", "").strip(),
            dingtalk_app_secret=_get("DINGTALK_APP_SECRET", "").strip(),
            admin_user_ids=admin_ids,
        )

    @property
    def shared_dify_key(self) -> bool:
        return bool(self.dify_general_api_key and self.dify_general_api_key == self.dify_aftersales_api_key)

    def dify_key_for_topic(self, topic_id: str) -> str:
        """Return the server-side Dify App API key for the requested tier."""
        if topic_id == "general_policy":
            return self.dify_general_api_key
        if topic_id == "aftersales_tech":
            return "" if self.shared_dify_key else self.dify_aftersales_api_key
        return ""
