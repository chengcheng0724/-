"""Dynamic runtime settings backed by SQLite with safe defaults and bootstrap locks."""

from __future__ import annotations

from copy import deepcopy
import json
import re
from typing import Any

from .config import GatewaySettings, OA_CARDS_CATALOG, TOPICS
from .storage import GatewayStorage

SETTINGS_KEY = "gateway_runtime_v1"

DEFAULT_GENERAL_SUGGESTIONS: tuple[tuple[str, ...], ...] = (
    ("忘记打卡了，怎么申请补卡？", "年假需要提前几天申请？", "周末加班可以申请调休吗？"),
    ("请病假需要提供哪些证明？", "我今年能休几天年假？", "病假超过 30 天会影响年终奖吗？"),
    ("考勤有异议，应该怎么申诉？", "事假应该提前多久申请？", "出差需要办理哪些手续？"),
)
DEFAULT_AFTERSALES_SUGGESTIONS: tuple[str, ...] = tuple(TOPICS["aftersales_tech"].sample_questions)
DEFAULT_POLICY_SUBTITLE = "今天有什么可以帮你？"
DEFAULT_AFTERSALES_SUBTITLE = "想了解哪些售后或工程问题？"
DEFAULT_POLICY_FOOTER = "AI 回答仅供参考，重要事项请与行政人事部核实"
DEFAULT_AFTERSALES_FOOTER = "请按设备手册和现场规程核实，建议不会自动记为已执行。"
DEFAULT_AFTERSALES_DEPARTMENTS: tuple[str, ...] = tuple(TOPICS["aftersales_tech"].allowed_departments or ())

ALLOWED_OA_CARD_IDS = frozenset(c["card_id"] for c in OA_CARDS_CATALOG)
ALLOWED_OA_OVERRIDE_FIELDS = ("title", "approval_chain", "notice")
_USER_ID_RE = re.compile(r"^[A-Za-z0-9_.\-]{1,80}$")


def _clean_text(value: Any, *, max_len: int, default: str = "") -> str:
    text = str(value if value is not None else "").strip()
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text)
    if not text:
        return default
    return text[:max_len]


def _normalize_general_suggestions(raw: Any) -> list[list[str]]:
    if not isinstance(raw, list):
        return [list(batch) for batch in DEFAULT_GENERAL_SUGGESTIONS]
    # Support either list[list[str]] (batches) or flat list[str] (chunked into groups of 3)
    if raw and all(isinstance(item, str) for item in raw):
        flat = [_clean_text(item, max_len=120) for item in raw]
        flat = [q for q in flat if q][:18]
        if not flat:
            return [list(batch) for batch in DEFAULT_GENERAL_SUGGESTIONS]
        return [flat[i : i + 3] for i in range(0, len(flat), 3)]
    batches: list[list[str]] = []
    for item in raw:
        if not isinstance(item, list):
            continue
        cleaned = [_clean_text(q, max_len=120) for q in item]
        cleaned = [q for q in cleaned if q][:6]
        if cleaned:
            batches.append(cleaned)
        if len(batches) >= 6:
            break
    return batches or [list(batch) for batch in DEFAULT_GENERAL_SUGGESTIONS]


def _normalize_str_list(raw: Any, *, default: tuple[str, ...], max_items: int, max_len: int) -> list[str]:
    if not isinstance(raw, list):
        return list(default)
    seen: set[str] = set()
    out: list[str] = []
    for item in raw:
        text = _clean_text(item, max_len=max_len)
        if text and text not in seen:
            seen.add(text)
            out.append(text)
        if len(out) >= max_items:
            break
    return out or list(default)


def _normalize_extra_admins(raw: Any, bootstrap_ids: set[str]) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for item in raw:
        if isinstance(item, str):
            uid = item.strip()
            name = uid
            depts: list[str] = []
        elif isinstance(item, dict):
            uid = str(item.get("user_id") or "").strip()
            name = _clean_text(item.get("name"), max_len=60, default=uid)
            raw_depts = item.get("departments")
            depts = (
                [_clean_text(d, max_len=60) for d in raw_depts if _clean_text(d, max_len=60)][:10]
                if isinstance(raw_depts, list)
                else []
            )
        else:
            continue
        if not uid or uid in bootstrap_ids or uid in seen:
            continue
        if not _USER_ID_RE.match(uid):
            raise ValueError(f"管理员账号格式无效：{uid}")
        seen.add(uid)
        out.append({"user_id": uid, "name": name, "departments": depts})
        if len(out) >= 50:
            break
    return out


def _normalize_oa_overrides(raw: Any) -> dict[str, dict[str, str]]:
    if not isinstance(raw, dict):
        return {}
    out: dict[str, dict[str, str]] = {}
    for card_id, fields in raw.items():
        if card_id not in ALLOWED_OA_CARD_IDS or not isinstance(fields, dict):
            continue
        cleaned: dict[str, str] = {}
        for key in ALLOWED_OA_OVERRIDE_FIELDS:
            if key in fields:
                val = _clean_text(fields.get(key), max_len=240)
                if val:
                    cleaned[key] = val
        if cleaned:
            out[card_id] = cleaned
    return out


class RuntimeSettingsStore:
    """In-memory cached runtime configuration persisted in SQLite."""

    def __init__(self, cfg: GatewaySettings, storage: GatewayStorage) -> None:
        self._cfg = cfg
        self._storage = storage
        self._bootstrap_admins = tuple(dict.fromkeys(cfg.admin_user_ids))
        self._bootstrap_set = set(self._bootstrap_admins)
        self._updated_at = ""
        self._updated_by = ""
        self._state = self._load_initial()

    def _defaults(self) -> dict[str, Any]:
        return {
            "announcement_enabled": False,
            "announcement_text": "",
            "policy_subtitle": DEFAULT_POLICY_SUBTITLE,
            "aftersales_subtitle": DEFAULT_AFTERSALES_SUBTITLE,
            "policy_footer": DEFAULT_POLICY_FOOTER,
            "aftersales_footer": DEFAULT_AFTERSALES_FOOTER,
            "general_suggestions": [list(b) for b in DEFAULT_GENERAL_SUGGESTIONS],
            "aftersales_suggestions": list(DEFAULT_AFTERSALES_SUGGESTIONS),
            "extra_admins": [],
            "aftersales_departments": list(DEFAULT_AFTERSALES_DEPARTMENTS),
            "oa_card_overrides": {},
            "rate_limit_per_minute": max(1, int(self._cfg.rate_limit_per_minute)),
        }

    def _load_initial(self) -> dict[str, Any]:
        defaults = self._defaults()
        row = self._storage.get_runtime_setting(SETTINGS_KEY)
        if not row:
            return defaults
        self._updated_at = str(row.get("updated_at") or "")
        self._updated_by = str(row.get("updated_by") or "")
        try:
            saved = json.loads(row["value_json"])
        except Exception:
            return defaults
        if not isinstance(saved, dict):
            return defaults
        return self._merge(defaults, saved)

    def _merge(self, base: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
        merged = deepcopy(base)
        if "announcement_enabled" in patch:
            merged["announcement_enabled"] = bool(patch["announcement_enabled"])
        if "announcement_text" in patch:
            merged["announcement_text"] = _clean_text(patch["announcement_text"], max_len=300, default="")
        if "policy_subtitle" in patch:
            merged["policy_subtitle"] = _clean_text(
                patch["policy_subtitle"], max_len=80, default=DEFAULT_POLICY_SUBTITLE
            )
        if "aftersales_subtitle" in patch:
            merged["aftersales_subtitle"] = _clean_text(
                patch["aftersales_subtitle"], max_len=80, default=DEFAULT_AFTERSALES_SUBTITLE
            )
        if "policy_footer" in patch:
            merged["policy_footer"] = _clean_text(
                patch["policy_footer"], max_len=140, default=DEFAULT_POLICY_FOOTER
            )
        if "aftersales_footer" in patch:
            merged["aftersales_footer"] = _clean_text(
                patch["aftersales_footer"], max_len=140, default=DEFAULT_AFTERSALES_FOOTER
            )
        if "general_suggestions" in patch:
            merged["general_suggestions"] = _normalize_general_suggestions(patch["general_suggestions"])
        if "aftersales_suggestions" in patch:
            merged["aftersales_suggestions"] = _normalize_str_list(
                patch["aftersales_suggestions"],
                default=DEFAULT_AFTERSALES_SUGGESTIONS,
                max_items=12,
                max_len=120,
            )
        if "extra_admins" in patch:
            merged["extra_admins"] = _normalize_extra_admins(patch["extra_admins"], self._bootstrap_set)
        if "aftersales_departments" in patch:
            merged["aftersales_departments"] = _normalize_str_list(
                patch["aftersales_departments"],
                default=DEFAULT_AFTERSALES_DEPARTMENTS,
                max_items=50,
                max_len=60,
            )
        if "oa_card_overrides" in patch:
            merged["oa_card_overrides"] = _normalize_oa_overrides(patch["oa_card_overrides"])
        if "rate_limit_per_minute" in patch:
            try:
                rate = int(patch["rate_limit_per_minute"])
            except (TypeError, ValueError) as exc:
                raise ValueError("每分钟限流次数必须是整数") from exc
            if rate < 5 or rate > 120:
                raise ValueError("每分钟限流次数须在 5 ~ 120 之间")
            merged["rate_limit_per_minute"] = rate
        return merged

    def admin_user_ids(self) -> set[str]:
        return self._bootstrap_set | {item["user_id"] for item in self._state["extra_admins"]}

    def aftersales_departments(self) -> tuple[str, ...]:
        return tuple(self._state["aftersales_departments"])

    def rate_limit_per_minute(self) -> int:
        return int(self._state["rate_limit_per_minute"])

    def merge_oa_card(self, card: dict[str, Any]) -> dict[str, Any]:
        merged = dict(card)
        override = self._state["oa_card_overrides"].get(card["card_id"])
        if override:
            for key in ALLOWED_OA_OVERRIDE_FIELDS:
                if override.get(key):
                    merged[key] = override[key]
        return merged

    def public_config(self) -> dict[str, Any]:
        s = self._state
        return {
            "announcement_enabled": bool(s["announcement_enabled"] and s["announcement_text"]),
            "announcement_text": s["announcement_text"] if s["announcement_enabled"] else "",
            "policy_subtitle": s["policy_subtitle"],
            "aftersales_subtitle": s["aftersales_subtitle"],
            "policy_footer": s["policy_footer"],
            "aftersales_footer": s["aftersales_footer"],
            "general_suggestions": deepcopy(s["general_suggestions"]),
            "aftersales_suggestions": list(s["aftersales_suggestions"]),
        }

    def admin_payload(self) -> dict[str, Any]:
        return {
            "settings": deepcopy(self._state),
            "bootstrap_admin_ids": list(self._bootstrap_admins),
            "oa_cards_defaults": [
                {
                    "card_id": c["card_id"],
                    "title": c["title"],
                    "approval_chain": c["approval_chain"],
                    "notice": c["notice"],
                }
                for c in OA_CARDS_CATALOG
            ],
            "updated_at": self._updated_at,
            "updated_by": self._updated_by,
        }

    def update(self, patch: dict[str, Any], *, updated_by: str) -> tuple[dict[str, Any], list[str]]:
        before = self._state
        after = self._merge(before, patch)
        changed = [k for k in after if after[k] != before[k]]
        row = self._storage.set_runtime_setting(
            SETTINGS_KEY,
            json.dumps(after, ensure_ascii=False),
            updated_by=updated_by,
        )
        self._state = after
        self._updated_at = str(row["updated_at"])
        self._updated_by = str(row["updated_by"])
        return self.admin_payload(), changed

    def reset(self, *, updated_by: str) -> dict[str, Any]:
        self._storage.delete_runtime_setting(SETTINGS_KEY)
        self._state = self._defaults()
        self._updated_at = ""
        self._updated_by = updated_by
        return self.admin_payload()
