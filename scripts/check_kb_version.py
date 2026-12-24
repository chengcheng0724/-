"""Inspect local policy files and the bound dataset. Write a baseline only after review."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from gateway.config import GatewaySettings
from gateway.kb_status import compare, fingerprint, read_index


async def check(approve=False):
    cfg = GatewaySettings.from_env(ROOT)
    credentials = cfg.datasets.get("general_policy")
    if not credentials:
        raise SystemExit("请配置 DIFY_GENERAL_DATASET_ID 和 DIFY_GENERAL_DATASET_KEY。")
    folder = cfg.kb_markdown_path.parent
    target = folder / "approved_version.json"
    previous = json.loads(target.read_text(encoding="utf-8")) if target.exists() else None
    local = fingerprint(folder, [])["files"]
    try:
        docs = await read_index(cfg.dify_base_url, *credentials, verify_folder=folder)
    except Exception as exc:
        raise SystemExit(f"无法核验全部远端切片，未更新版本。错误类型 {type(exc).__name__}") from None
    candidate = fingerprint(folder, docs)
    if candidate["files"] != local or compare(folder, docs, candidate) != "verified":
        raise SystemExit("本地与远端文档清单不一致、文件已修改或切片未就绪，未更新版本。")
    for doc in docs:
        print(doc["name"], doc["ready"], "/", doc["segments"], doc["digest"][:12])
    status = compare(folder, docs, previous)
    print("版本检查", status)
    if status == "verified":
        return 0
    if not approve:
        print("请逐项复核原文完整性、规则参数、审批说明与页码。完成核对后才可用 --approve 写入基线。")
        return 1
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=folder, delete=False) as out:
        json.dump(candidate, out, ensure_ascii=False, indent=2)
        out.write("\n")
    os.replace(out.name, target)
    print("已更新版本基线，请重载网关并复测。")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--approve", action="store_true", help="确认已人工复核并写入当前版本")
    raise SystemExit(asyncio.run(check(parser.parse_args().approve)))
