"""Validate deployment settings without accessing the running gateway or printing credentials."""
from dataclasses import replace
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from gateway.app import create_app
from gateway.config import GatewaySettings


def validate(settings: GatewaySettings) -> dict:
    with tempfile.TemporaryDirectory(prefix="hxl-preflight-") as directory:
        cfg = replace(settings, production=True, db_path=Path(directory) / "preflight.db")
        try:
            gateway = create_app(cfg)
        except ValueError as exc:
            return {"ready": False, "reason": str(exc)}
        checks = {
            "钉钉应用标识": bool(cfg.dingtalk_agent_id),
            "正式管理员": bool(cfg.admin_user_ids),
            "全员知识库应用": bool(cfg.dify_general_api_key),
            "本地手册": bool(gateway.state.retriever.by_id),
            "员工网页": (cfg.web_dir / "index.html").is_file(),
        }
        return {"ready": all(checks.values()), "checks": checks}


if __name__ == "__main__":
    report = validate(GatewaySettings.from_env(ROOT))
    print("离线生产配置检查，仅验证本机启动条件。未请求钉钉、Dify 或公网服务。")
    for item, ok in report.get("checks", {}).items():
        print(item, "通过" if ok else "缺失")
    if not report["ready"]:
        print(report.get("reason", "请核对未通过的配置项。"))
        sys.exit(1)
    print("PREFLIGHT_OK")
