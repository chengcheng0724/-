"""Verify the approved local edition and the indexed Dify paragraphs, not just filenames."""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import time
from urllib.parse import quote

import httpx

LABELS = {
    "verified": "本地原文与已核验的远端版本一致",
    "changed": "制度版本有变化，已暂停旧版试算和本地引文",
    "indexing": "远端文档尚未全部就绪",
    "offline": "暂时无法核对远端版本",
    "unconfigured": "尚未配置远端索引核对",
    "unreviewed": "尚未确认版本基线",
    "remote": "远端索引状态已读取",
}


def fingerprint(folder: Path, docs):
    return {
        "files": {p.name: hashlib.sha3_256(p.read_bytes()).hexdigest()
                  for p in sorted(folder.glob("*.md")) if not p.name.startswith("04_F08")},
        "index": {d["name"]:d["digest"] for d in docs},
    }


def compare(folder, docs, baseline):
    if not docs or any(d["status"]!="completed" or not d["segments"] or d["segments"]!=d["ready"] for d in docs):
        return "indexing"
    if not baseline:
        return "unreviewed"
    current = fingerprint(folder, docs)
    if len(current["index"])!=len(docs) or set(current["files"])!=set(current["index"]):
        return "changed"
    return "verified" if baseline == current else "changed"


async def pages(client, path):
    items = []
    for page in range(1,101):
        response = await client.get(path, params={"page":page,"limit":100})
        response.raise_for_status()
        batch = response.json()
        items.extend(batch["data"])
        if not batch.get("has_more"):
            if len(items) != batch["total"] or len({i["id"] for i in items}) != len(items):
                raise ValueError("Incomplete index")
            return items
    raise ValueError("Excessive page count")


async def read_index(base, dataset, key, verify_folder=None):
    if not re.fullmatch(r"[a-zA-Z0-9_-]+",dataset):
        raise ValueError("Invalid dataset")
    async with httpx.AsyncClient(base_url=f"{base}/datasets/{dataset}/",timeout=6,
                                 headers={"Authorization":"Bearer "+key},follow_redirects=False) as client:
        records = await pages(client,"documents")
        docs = []
        for record in records:
            name = record["name"]
            state = record["indexing_status"]
            if not record["enabled"] or record["archived"]:
                state = "disabled"
            pieces = await pages(client,"documents/"+quote(record["id"],safe="")+"/segments") if state=="completed" else []
            pieces.sort(key=lambda i:i["position"])
            ready = sum(p["enabled"] and p["status"]=="completed" for p in pieces)
            if verify_folder is not None:
                allowed = {p.name:p for p in verify_folder.glob("*.md")}
                if name not in allowed:
                    raise ValueError("Unknown document")
                original = re.sub(r"\s+", "", allowed[name].read_text(encoding="utf-8"))
                if not all(re.sub(r"\s+", "", p["content"]) in original for p in pieces):
                    raise ValueError("Segment not in approved file")
            canonical = [(p["position"],p["content"],p.get("answer"),p.get("keywords")) for p in pieces]
            digest = hashlib.sha256(json.dumps(canonical,ensure_ascii=False,sort_keys=True).encode()).hexdigest()
            docs.append(dict(name=name,status=state,ready=ready,segments=len(pieces),digest=digest))
        return docs


class IndexMonitor:
    def __init__(self, cfg):
        self.cfg = cfg
        self.folder = cfg.kb_markdown_path.parent
        self.local = fingerprint(self.folder,[])["files"]
        self.cache = {}
        self.locks = {}
        self.baseline_file = self.folder/"approved_version.json"
        self.baseline = json.loads(self.baseline_file.read_text(encoding="utf-8")) if self.baseline_file.exists() else None

    def sync_local_snapshot(self) -> None:
        """Refresh local file snapshot in mock/unconfigured mode after admin local import."""
        if "general_policy" not in self.cfg.datasets and self.baseline is None:
            self.local = fingerprint(self.folder, [])["files"]

    async def status(self, topic="general_policy", refresh=False):
        general = topic=="general_policy"
        cred = self.cfg.datasets.get(topic)
        async with self.locks.setdefault(topic,asyncio.Lock()):
            now = time.monotonic()
            docs,checked,ok = self.cache.get(topic,([],0,False))
            if cred and (refresh or not checked or now-checked >= (60 if ok else 10)):
                try:
                    docs = await asyncio.wait_for(read_index(self.cfg.dify_base_url,*cred),timeout=15)
                    ok = True
                except (httpx.HTTPError, TimeoutError, ValueError, KeyError, TypeError):
                    docs,ok = [],False
                self.cache[topic] = (docs,time.monotonic(),ok)
            state = "unconfigured"
            if cred:
                state = "offline" if not ok else (compare(self.folder,docs,self.baseline) if general else "remote")
            if general:
                local_files = fingerprint(self.folder,[])["files"]
                if self.local != local_files or (self.baseline and self.baseline["files"]!=local_files):
                    state = "changed"
            return {"state":state,"label":LABELS[state],"documents":docs,
                    "ready":sum(i["ready"] for i in docs),"segments":sum(i["segments"] for i in docs),
                    "version": hashlib.sha256(json.dumps({d["name"]:d["digest"] for d in docs},sort_keys=True).encode()).hexdigest()[:12] if docs else ""}

    async def approve_baseline(self, topic="general_policy"):
        if topic != "general_policy":
            raise ValueError("仅支持刷新全员行政制度知识库基线。")
        cred = self.cfg.datasets.get(topic)
        if not cred:
            raise ValueError("尚未配置 DIFY_GENERAL_DATASET_ID 或 DIFY_GENERAL_DATASET_KEY，无法核验远端切片。")
        async with self.locks.setdefault(topic, asyncio.Lock()):
            docs = await asyncio.wait_for(
                read_index(self.cfg.dify_base_url, *cred, verify_folder=self.folder),
                timeout=20,
            )
            candidate = fingerprint(self.folder, docs)
            if compare(self.folder, docs, candidate) != "verified":
                raise ValueError("远端文档与本地制度清单不一致，或切片尚未全部就绪，未更新版本基线。")
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.folder, delete=False) as out:
                json.dump(candidate, out, ensure_ascii=False, indent=2)
                out.write("\n")
            os.replace(out.name, self.baseline_file)
            self.baseline = candidate
            self.local = candidate["files"]
            self.cache[topic] = (docs, time.monotonic(), True)
        return await self.status(topic=topic, refresh=False)

