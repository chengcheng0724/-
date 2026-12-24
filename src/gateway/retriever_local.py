"""Local verbatim clause retriever over V1 cleaned handbook Markdown (M2-02)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
from typing import Any


_PAGE_TAG_RE = re.compile(r"\[(?:页码：)?(p\.\d+(?:[-–]\d+)?)\]")
_BOLD_CLAUSE_RE = re.compile(r"^\[(?P<page>p\.\d+)\]\s+\*\*(?P<cid>[0-9]+(?:\.[0-9]+)*(?:-[A-Za-z0-9.]+)?)\*\*\s*(?:\[原条款号：[^\]]+\]\s*)?(?P<body>.+)$")
_HEADING_RE = re.compile(r"^(#{1,3})\s+(?P<title>.+?)$")
_SUB_BULLET_RE = re.compile(r"^\[(?P<page>p\.\d+)\]\s+(?:- \*\s+(?P<bullet>.+)|(?P<body>(?:（\d+）|\d+\.)\s*.+))$")
_CLAUSE_REF_RE = re.compile(
    r"(?<![\d.])(\d+\.\d+(?:[-/.]\d+){0,3}(?:-[AB])?)(?!\d|\.\d)"
    r"(?:[ \t]*第?[ \t]*[（(](\d{1,4})[）)](?:项)?)?"
)


@dataclass(frozen=True)
class ClauseEntry:
    """Single indexed clause or subsection from V1 cleaned policy handbook or supplemental docs."""

    clause_id: str
    page: str
    section_title: str
    text: str
    source_doc: str = "《管理制度汇编》（V1 清洗校对版）"
    source_kind: str = ""

    def to_dict(self, highlights: list[str] | None = None) -> dict[str, Any]:
        out: dict[str, Any] = {
            "clause_id": self.clause_id,
            "page": self.page,
            "section_title": self.section_title,
            "snippet": self.text,
            "source_doc": self.source_doc,
            "highlights": highlights or [],
        }
        if self.source_kind:
            out["source_kind"] = self.source_kind
        return out


_SKIP_EXTRA_KB_DOCS = frozenset(
    {
        "02_跨章联动规则矩阵.md",
        "03_未入库外部制度边界声明.md",
    }
)


class LocalPolicyRetriever:
    """Deterministic in-memory indexer & lookup engine for verbatim handbook clauses and V1 supplements."""

    def __init__(self, kb_markdown_path: Path) -> None:
        self.kb_markdown_path = Path(kb_markdown_path)
        self.entries: list[ClauseEntry] = []
        self.by_id: dict[str, ClauseEntry] = {}
        self.extra_entries: list[ClauseEntry] = []
        self.extra_doc_counts: dict[str, int] = {}
        self.reload()

    def reload(self) -> None:
        """Reload core handbook clauses and all supplemental V1 Markdown documents in-place."""
        self.entries = []
        self.by_id = {}
        self.extra_entries = []
        self.extra_doc_counts = {}
        self._load()
        self._load_extra_docs()

    def _load_extra_docs(self) -> None:
        folder = self.kb_markdown_path.parent
        if not folder.is_dir():
            return
        core_name = self.kb_markdown_path.name
        for path in sorted(folder.glob("*.md")):
            if (
                not path.is_file()
                or path.name == core_name
                or path.name in _SKIP_EXTRA_KB_DOCS
                or path.name.startswith("04_F08")
            ):
                continue
            try:
                raw_text = path.read_text(encoding="utf-8")
            except OSError:
                continue
            doc_title = path.stem.strip() or path.name
            section = doc_title
            buf: list[str] = []
            added = 0

            def _flush() -> None:
                nonlocal buf, added
                body = "\n".join(buf).strip()
                buf = []
                if not body or len(re.sub(r"\s+", "", body)) < 8:
                    return
                for start in range(0, len(body), 480):
                    part = body[start : start + 480].strip()
                    if not part:
                        continue
                    self.extra_entries.append(
                        ClauseEntry(
                            clause_id=f"《{doc_title}》",
                            page="补充制度",
                            section_title=section,
                            text=part,
                            source_doc=f"《{doc_title}》（补充入库）",
                            source_kind="retrieval",
                        )
                    )
                    added += 1

            for raw_line in raw_text.splitlines():
                line = raw_line.strip()
                if not line:
                    if sum(len(x) for x in buf) >= 240:
                        _flush()
                    continue
                if line.startswith("> 文档来源：") or line.startswith("> 效力说明：") or line.startswith("> ["):
                    continue
                h_match = _HEADING_RE.match(line)
                if h_match:
                    _flush()
                    section = h_match.group("title").strip() or doc_title
                    continue
                buf.append(line)
                if sum(len(x) for x in buf) >= 420:
                    _flush()
            _flush()
            if added > 0:
                self.extra_doc_counts[doc_title] = added

    def list_documents(self) -> list[dict[str, Any]]:
        docs: list[dict[str, Any]] = [
            {
                "title": "管理制度汇编",
                "kind": "core",
                "clauses": len(self.entries),
            }
        ]
        for title, count in self.extra_doc_counts.items():
            docs.append({"title": title, "kind": "supplement", "clauses": count})
        return docs

    def _load(self) -> None:
        if not self.kb_markdown_path.is_file():
            return
        lines = self.kb_markdown_path.read_text(encoding="utf-8").splitlines()
        current_h1 = ""
        current_h2 = ""
        current_h3 = ""
        current_h3_id = ""
        current_h3_page = ""
        section_bullets: list[str] = []

        def _flush_section_bullets() -> None:
            nonlocal section_bullets
            if current_h3_id and section_bullets:
                joined = "\n".join(section_bullets)
                if current_h3_id not in self.by_id:
                    entry = ClauseEntry(
                        clause_id=current_h3_id,
                        page=current_h3_page or "p.1",
                        section_title=current_h3 or current_h2 or current_h1,
                        text=joined,
                    )
                    self.entries.append(entry)
                    self.by_id[current_h3_id] = entry
            section_bullets = []

        last_clause = ""
        for raw in lines:
            line = raw.strip()
            if not line:
                continue

            h_match = _HEADING_RE.match(line)
            if h_match:
                last_clause = ""
                level = len(h_match.group(1))
                raw_title = h_match.group("title")
                page_m = _PAGE_TAG_RE.search(raw_title)
                page = page_m.group(1) if page_m else ""
                clean_title = re.sub(r"\s*\[(?:原条款号|页码)：[^\]]+\]", "", raw_title).strip()
                if level == 1:
                    _flush_section_bullets()
                    current_h1 = clean_title
                    current_h2 = ""
                    current_h3 = ""
                    current_h3_id = ""
                elif level == 2:
                    _flush_section_bullets()
                    current_h2 = clean_title
                    current_h3 = ""
                    current_h3_id = ""
                    sec_m = re.match(r"^(\d+\.\d+(?:\.\d+)*)\b", clean_title)
                    if sec_m:
                        current_h3_id = sec_m.group(1)
                        current_h3 = clean_title
                        current_h3_page = page
                else:
                    _flush_section_bullets()
                    current_h3 = clean_title
                    current_h3_page = page
                    sec_m = re.match(r"^([0-9]+(?:\.[0-9]+)*(?:-[A-Za-z0-9.]+)?)\b", clean_title)
                    current_h3_id = sec_m.group(1) if sec_m else ""
                continue

            bold_m = _BOLD_CLAUSE_RE.match(line)
            if bold_m:
                cid = bold_m.group("cid")
                page = bold_m.group("page")
                last_clause = cid
                body = re.sub(r"\s*\[待人事确认 F\d+[^\]]*\]", "", bold_m.group("body")).strip()
                section = current_h3 or current_h2 or current_h1 or "总则"
                entry = ClauseEntry(
                    clause_id=cid,
                    page=page,
                    section_title=section,
                    text=body,
                )
                self.entries.append(entry)
                if cid not in self.by_id:
                    self.by_id[cid] = entry
                continue

            sub = re.match(r"\[(p\.\d+)\] （(\d+)）\s*(.+)", line)
            if sub and last_clause == "4.2-2.5.5":
                cid = f"{last_clause}({sub[2]})"
                entry = ClauseEntry(cid, sub[1], current_h3, sub[3])
                self.entries.append(entry)
                self.by_id[cid] = entry
                continue
            bullet_m = _SUB_BULLET_RE.match(line)
            if bullet_m and current_h3_id:
                if not current_h3_page:
                    current_h3_page = bullet_m.group("page")
                section_bullets.append((bullet_m.group("bullet") or bullet_m.group("body")).strip())

        _flush_section_bullets()

    @staticmethod
    def extract_clause_refs(text: str) -> list[str]:
        """Extract canonical clause IDs mentioned in text, preserving order."""
        seen: set[str] = set()
        refs: list[str] = []
        for match in _CLAUSE_REF_RE.finditer(text or ""):
            if re.fullmatch(r"\d+\.\d+", match[1]) and re.match(
                r"\s*(?:元|天|日|分钟|小时|个月|年(?!假|休假)|倍|%|％|块)", text[match.end():match.end()+12]
            ):
                continue
            raw = match.group(1).replace("/", "-")
            if raw.startswith("4.2."):
                raw = "4.2-" + raw[4:]
            if raw == "4.2-2.5.5" and match[2]:
                raw += f"({match[2]})"
            if raw not in seen:
                seen.add(raw)
                refs.append(raw)
        return refs

    def answer_citations(self, text: str, query: str, evidence=()) -> list[dict[str, Any]]:
        """Resolve only cited handbook clauses, independently of the UI preview size."""
        refs = self.extract_clause_refs(text)
        # A bullet can arrive without its parent heading. Require a verbatim quote,
        # matching page and unique local source before restoring the parent.
        compact = re.sub(r"[\s*]", "", text)
        for resource in evidence:
            for page, quote in re.findall(r"\[(p\.\d+)\]\s*[（(]\d+[）)]\s*([^\n；;。]+)", resource["snippet"]):
                quote = re.sub(r"\s+", "", quote)
                if len(quote) < 10 or quote not in compact or not re.search(re.escape(page) + r"(?!\d)", compact):
                    continue
                matches = [cid for cid, item in self.by_id.items()
                           if item.page == page and quote in re.sub(r"\s+", "", item.text)]
                if len(matches) == 1:
                    refs.append(matches[0])
        return self.lookup_clauses(refs, query_hint=query, max_items=16)

    def _resolve_clause(self, cid: str, query_hint: str = "") -> ClauseEntry | None:
        normalized = cid.strip().replace("/", "-")
        if normalized.startswith("4.2."):
            normalized = "4.2-" + normalized[4:]

        if normalized == "5.2.3.4":
            if "工伤" in query_hint or "电动车" in query_hint:
                normalized = "5.2.3.4-A"
            else:
                normalized = "5.2.3.4-B"

        if normalized in self.by_id:
            return self.by_id[normalized]

        # Never substitute a different clause for a missing reference.
        return None

    def lookup_clauses(
        self,
        clause_ids: list[str],
        query_hint: str = "",
        max_items: int = 6,
    ) -> list[dict[str, Any]]:
        """Return verbatim source snippets for requested clause identifiers."""
        results: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        highlights = self._extract_keywords(query_hint)
        for cid in clause_ids:
            entry = self._resolve_clause(cid, query_hint=query_hint)
            if entry and entry.clause_id not in seen_ids:
                seen_ids.add(entry.clause_id)
                results.append(entry.to_dict(highlights=highlights[:6]))
                if len(results) >= max_items:
                    break
        return results

    @staticmethod
    def _extract_keywords(query: str) -> list[str]:
        if not query:
            return []
        domain_terms = [
            "迟到", "早退", "旷工", "漏卡", "补卡", "补登", "出差", "事假", "病假",
            "年假", "年休假", "婚假", "产假", "护理假", "陪产假", "丧假", "工伤",
            "加班", "补休", "25元", "日工资", "21.75", "绩效", "书面警告", "严重警告",
            "口头警告", "记过", "除名", "申诉", "年终奖", "医疗期", "辞退", "高温补贴",
            "保密", "离职", "交接", "法律", "法规", "158", "173", "7天", "15天",
        ]
        found = [term for term in domain_terms if term in query]
        if "补卡" in query or "忘记打卡" in query:
            found.extend(["漏卡", "补登"])
        # Add 2-char CJK chunks if domain terms are sparse
        if len(found) < 3:
            cjk = "".join(re.findall(r"[\u4e00-\u9fff]+", query))
            for i in range(max(0, len(cjk) - 1)):
                bg = cjk[i : i + 2]
                if bg not in found and bg not in {"我的", "可以", "多少", "怎么", "请问", "公司", "制度"}:
                    found.append(bg)
                if len(found) >= 8:
                    break
        return found

    def search(self, query: str, top_k: int = 4) -> list[dict[str, Any]]:
        """Score and retrieve top verbatim clauses matching a user query (handbook + supplemental docs)."""
        q_clean = (query or "").strip()
        keywords = self._extract_keywords(q_clean)
        all_entries = [*self.entries, *self.extra_entries]
        if not all_entries:
            return []
        scored: list[tuple[int, ClauseEntry]] = []
        for entry in all_entries:
            haystack = f"{entry.clause_id} {entry.section_title} {entry.text}"
            score = 0
            if q_clean and len(q_clean) >= 2 and q_clean in haystack:
                score += 12 if q_clean in f"{entry.clause_id} {entry.section_title}" else 8
            for kw in keywords:
                if kw in haystack:
                    score += 3 if len(kw) >= 3 else 1
            if entry.clause_id in q_clean:
                score += 10
            if score > 0:
                scored.append((score, entry))
        scored.sort(key=lambda item: (-item[0], item[1].clause_id))
        return [entry.to_dict(highlights=keywords[:6]) for _, entry in scored[:top_k]]
