"""SQLite storage for employee feedback (F07) and masked audit logs (M1-06)."""

from __future__ import annotations

from contextlib import contextmanager, closing
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
from typing import Any
import uuid

from .config import mask_sensitive_text


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


class GatewayStorage:
    """Thread-safe lightweight SQLite repository for feedback and audit trails."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_db()

    @contextmanager
    def _connect(self):
        conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        with closing(conn), conn:
            conn.row_factory = sqlite3.Row
            yield conn

    def init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS saved_sources (
                    owner TEXT NOT NULL, refs TEXT NOT NULL, created_at TEXT NOT NULL,
                    PRIMARY KEY(owner, refs)
                );
                CREATE TABLE IF NOT EXISTS feedback (
                    id TEXT PRIMARY KEY,
                    message_id TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    user_name TEXT NOT NULL,
                    departments TEXT NOT NULL,
                    topic_id TEXT NOT NULL,
                    query TEXT NOT NULL,
                    answer_excerpt TEXT NOT NULL,
                    rating TEXT NOT NULL,
                    error_tag TEXT NOT NULL DEFAULT '',
                    comment TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'open',
                    created_at TEXT NOT NULL,
                    resolved_at TEXT DEFAULT '',
                    resolved_by TEXT DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS audit_logs (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    user_name TEXT NOT NULL,
                    departments TEXT NOT NULL,
                    topic_id TEXT NOT NULL,
                    action TEXT NOT NULL,
                    status_code INTEGER NOT NULL,
                    query_masked TEXT NOT NULL DEFAULT '',
                    engine_mode TEXT NOT NULL DEFAULT '',
                    hit_status TEXT NOT NULL DEFAULT '',
                    latency_ms INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS runtime_settings (
                    key TEXT PRIMARY KEY,
                    value_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    updated_by TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS doc_ingest_jobs (
                    id TEXT PRIMARY KEY,
                    filename TEXT NOT NULL,
                    stored_name TEXT NOT NULL,
                    file_ext TEXT NOT NULL,
                    file_size INTEGER NOT NULL,
                    char_count INTEGER NOT NULL,
                    page_count INTEGER NOT NULL DEFAULT 0,
                    content_text TEXT NOT NULL,
                    chunk_mode TEXT NOT NULL DEFAULT 'auto',
                    segment_count INTEGER NOT NULL DEFAULT 0,
                    chunks_preview_json TEXT NOT NULL DEFAULT '[]',
                    ai_doc_type TEXT NOT NULL DEFAULT '',
                    ai_tier TEXT NOT NULL DEFAULT '',
                    ai_summary TEXT NOT NULL DEFAULT '',
                    ai_reason TEXT NOT NULL DEFAULT '',
                    ai_confidence TEXT NOT NULL DEFAULT '',
                    ai_source TEXT NOT NULL DEFAULT '',
                    final_doc_type TEXT NOT NULL DEFAULT '',
                    final_tier TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'pending_review',
                    dify_document_id TEXT NOT NULL DEFAULT '',
                    dify_batch TEXT NOT NULL DEFAULT '',
                    completed_segments INTEGER NOT NULL DEFAULT 0,
                    total_segments INTEGER NOT NULL DEFAULT 0,
                    error_message TEXT NOT NULL DEFAULT '',
                    overlap_report_json TEXT NOT NULL DEFAULT '{}',
                    dedup_mode TEXT NOT NULL DEFAULT 'keep_all',
                    drop_indices_json TEXT NOT NULL DEFAULT '[]',
                    effective_date TEXT NOT NULL DEFAULT '',
                    priority_mode INTEGER NOT NULL DEFAULT 0,
                    superseded_doc TEXT NOT NULL DEFAULT '',
                    dedup_dropped INTEGER NOT NULL DEFAULT 0,
                    created_by TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    imported_by TEXT NOT NULL DEFAULT '',
                    imported_at TEXT NOT NULL DEFAULT ''
                );
                """
            )
            conn.executescript("""
                CREATE INDEX IF NOT EXISTS feedback_queue ON feedback(status, rating, created_at);
                CREATE INDEX IF NOT EXISTS audit_date ON audit_logs(created_at);
            """)
            cols = {row["name"] for row in conn.execute("PRAGMA table_info(audit_logs)").fetchall()}
            if "hit_status" not in cols:
                conn.execute("ALTER TABLE audit_logs ADD COLUMN hit_status TEXT NOT NULL DEFAULT ''")
            doc_cols = {row["name"] for row in conn.execute("PRAGMA table_info(doc_ingest_jobs)").fetchall()}
            for col_name, col_def in (
                ("overlap_report_json", "TEXT NOT NULL DEFAULT '{}'"),
                ("dedup_mode", "TEXT NOT NULL DEFAULT 'keep_all'"),
                ("drop_indices_json", "TEXT NOT NULL DEFAULT '[]'"),
                ("effective_date", "TEXT NOT NULL DEFAULT ''"),
                ("priority_mode", "INTEGER NOT NULL DEFAULT 0"),
                ("superseded_doc", "TEXT NOT NULL DEFAULT ''"),
                ("dedup_dropped", "INTEGER NOT NULL DEFAULT 0"),
            ):
                if col_name not in doc_cols:
                    conn.execute(f"ALTER TABLE doc_ingest_jobs ADD COLUMN {col_name} {col_def}")

    def set_saved_sources(self, owner: str, refs: list[str], saved: bool) -> None:
        key = ",".join(refs)
        with self._connect() as conn:
            if saved:
                conn.execute("INSERT OR IGNORE INTO saved_sources VALUES(?,?,?)", (owner, key, _utc_now_iso()))
            else:
                conn.execute("DELETE FROM saved_sources WHERE owner=? AND refs=?", (owner, key))

    def saved_sources(self, owner: str) -> list[list[str]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT refs FROM saved_sources WHERE owner=? ORDER BY created_at DESC, rowid DESC", (owner,))
            return [r["refs"].split(",") for r in rows]

    def create_feedback(
        self,
        *,
        message_id: str,
        user_id: str,
        user_name: str,
        departments: list[str],
        topic_id: str,
        query: str,
        answer_excerpt: str,
        rating: str,
        error_tag: str = "",
        comment: str = "",
    ) -> dict[str, Any]:
        record_id = f"fb_{uuid.uuid4().hex[:10]}"
        status = "resolved" if rating == "accurate" else "open"
        created_at = _utc_now_iso()
        masked_query = mask_sensitive_text(query)
        masked_excerpt = mask_sensitive_text(answer_excerpt[:400])
        masked_comment = mask_sensitive_text(comment)
        dept_text = ",".join(departments)

        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO feedback (
                    id, message_id, user_id, user_name, departments, topic_id,
                    query, answer_excerpt, rating, error_tag, comment, status,
                    created_at, resolved_at, resolved_by
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record_id,
                    message_id,
                    user_id,
                    user_name,
                    dept_text,
                    topic_id,
                    masked_query,
                    masked_excerpt,
                    rating,
                    error_tag,
                    masked_comment,
                    status,
                    created_at,
                    created_at if status == "resolved" else "",
                    "auto" if status == "resolved" else "",
                ),
            )
        return self.get_feedback(record_id) or {}

    def get_feedback(self, feedback_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM feedback WHERE id = ?", (feedback_id,)).fetchone()
        return dict(row) if row else None

    def list_feedback(self, status: str | None = None, rating: str | None = None, limit: int = 100, offset: int = 0) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if status:
            clauses.append("status = ?")
            params.append(status)
        if rating:
            clauses.append("rating = ?")
            params.append(rating)
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM feedback {where_sql} ORDER BY created_at DESC, rowid DESC LIMIT ? OFFSET ?"
        params.extend([max(1, min(limit, 500)), max(0, offset)])
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [{**dict(r), **{k: mask_sensitive_text(r[k]) for k in ("query", "answer_excerpt", "comment")}} for r in rows]

    def get_feedback_stats(self) -> dict[str, int]:
        with self._connect() as conn:
            total = conn.execute("SELECT COUNT(*) FROM feedback").fetchone()[0]
            accurate = conn.execute("SELECT COUNT(*) FROM feedback WHERE rating = 'accurate'").fetchone()[0]
            errors_open = conn.execute(
                "SELECT COUNT(*) FROM feedback WHERE rating = 'error' AND status = 'open'"
            ).fetchone()[0]
            errors_resolved = conn.execute(
                "SELECT COUNT(*) FROM feedback WHERE rating = 'error' AND status = 'resolved'"
            ).fetchone()[0]
        return {
            "total": int(total),
            "accurate": int(accurate),
            "errors_open": int(errors_open),
            "errors_resolved": int(errors_resolved),
        }

    def resolve_feedback(self, feedback_id: str, resolved_by: str) -> dict[str, Any] | None:
        now = _utc_now_iso()
        with self._connect() as conn:
            cur = conn.execute(
                """
                UPDATE feedback
                SET status = 'resolved', resolved_at = ?, resolved_by = ?
                WHERE id = ?
                """,
                (now, resolved_by, feedback_id),
            )
            if cur.rowcount == 0:
                return None
        return self.get_feedback(feedback_id)

    def record_audit(
        self,
        *,
        user_id: str,
        user_name: str,
        departments: list[str],
        topic_id: str,
        action: str,
        status_code: int,
        query: str = "",
        engine_mode: str = "",
        hit_status: str = "",
        latency_ms: int = 0,
    ) -> dict[str, Any]:
        audit_id = f"aud_{uuid.uuid4().hex[:10]}"
        created_at = _utc_now_iso()
        masked_query = mask_sensitive_text(query)[:300]
        dept_text = ",".join(departments)
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO audit_logs (
                    id, user_id, user_name, departments, topic_id, action,
                    status_code, query_masked, engine_mode, hit_status, latency_ms, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    audit_id,
                    user_id,
                    user_name,
                    dept_text,
                    topic_id,
                    action,
                    status_code,
                    masked_query,
                    engine_mode,
                    hit_status,
                    latency_ms,
                    created_at,
                ),
            )
        return {
            "id": audit_id,
            "user_id": user_id,
            "topic_id": topic_id,
            "status_code": status_code,
            "query_masked": masked_query,
            "hit_status": hit_status,
        }

    def get_query_insights(self, limit: int = 10, days: int = 0, topic: str = "") -> dict[str, Any]:
        """Aggregate the same filtered set for totals, daily volume, latest results and gaps."""
        cap = max(1, min(limit, 50))
        where = ["action IN ('chat_query','chat_interrupted','chat_error','cross_tier_denied')"]
        args = []
        if days:
            where.append("created_at >= datetime('now','+8 hours','start of day',?,'-8 hours')")
            args.append(f"-{days - 1} days")
        if topic:
            where.append("topic_id = ?")
            args.append(topic)
        base = f"""
            WITH logs AS (
                SELECT rowid AS seq, created_at, topic_id, action, latency_ms, user_id,
                       masked(query_masked) AS question,
                       date(substr(created_at,1,19), '+8 hours') AS day,
                       CASE WHEN action = 'cross_tier_denied' THEN 'denied'
                            WHEN action IN ('chat_error','chat_interrupted') THEN 'error'
                            ELSE COALESCE(NULLIF(hit_status,''), 'unknown') END AS result
                FROM audit_logs WHERE {' AND '.join(where)}
            ) """
        with self._connect() as conn:
            conn.create_function("masked", 1, mask_sensitive_text)
            def rows(sql, *extra):
                return [dict(row) for row in conn.execute(base + sql, [*args, *extra])]

            totals = rows("""SELECT count(*) AS total_queries, count(DISTINCT user_id) AS active_users,
                           COALESCE(round(avg(CASE WHEN action='chat_query' THEN latency_ms END)),0) AS avg_latency_ms
                           FROM logs WHERE result != 'denied'""")[0]
            counts = dict.fromkeys(("hit", "miss", "error", "boundary_refusal", "clarify", "related", "unavailable", "unknown"), 0)
            for row in rows("SELECT result, count(*) AS n FROM logs GROUP BY result"):
                counts[row["result"]] = row["n"]
            totals["cross_tier_denied_count"] = counts.pop("denied", 0)
            totals["by_hit_status"] = counts
            totals["by_topic"] = {r["topic_id"]: r["n"] for r in rows(
                "SELECT topic_id, count(*) AS n FROM logs WHERE result != 'denied' GROUP BY topic_id")}
            totals["trend"] = rows("""SELECT day, count(*) AS queries, count(DISTINCT user_id) AS users
                                    FROM logs WHERE result != 'denied' GROUP BY day ORDER BY day DESC LIMIT 30""")[::-1]
            totals["top_queries"] = rows("""
                SELECT question AS query_masked, topic_id, n AS count, result AS last_hit_status FROM (
                    SELECT *, count(*) OVER (PARTITION BY topic_id, question) AS n,
                              row_number() OVER (PARTITION BY topic_id, question ORDER BY created_at DESC, seq DESC) AS position
                    FROM logs WHERE result != 'denied' AND question != ''
                ) WHERE position=1 ORDER BY n DESC, created_at DESC, seq DESC LIMIT ?""", cap)
            totals["missed_or_refused_queries"] = rows("""
                SELECT question AS query_masked, topic_id, result AS hit_status, count(*) AS count,
                       max(created_at) AS created_at FROM logs
                WHERE result IN ('miss','boundary_refusal','error','unavailable','related') AND question != ''
                GROUP BY topic_id, question, result ORDER BY count DESC, created_at DESC LIMIT ?""", cap)
        return totals

    def list_audit(self, limit: int = 50, offset: int = 0) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM audit_logs ORDER BY created_at DESC, rowid DESC LIMIT ? OFFSET ?",
                (max(1, min(limit, 500)), max(0, offset)),
            ).fetchall()
        return [{**dict(r), "query_masked": mask_sensitive_text(r["query_masked"])} for r in rows]

    def export_feedback(self, status: str | None = None, rating: str | None = None, limit: int = 2000) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if status:
            clauses.append("status = ?")
            params.append(status)
        if rating:
            clauses.append("rating = ?")
            params.append(rating)
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM feedback {where_sql} ORDER BY created_at DESC, rowid DESC LIMIT ?"
        params.append(max(1, min(limit, 5000)))
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [{**dict(r), **{k: mask_sensitive_text(r[k]) for k in ("query", "answer_excerpt", "comment")}} for r in rows]

    def export_audit(self, limit: int = 5000) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM audit_logs ORDER BY created_at DESC, rowid DESC LIMIT ?",
                (max(1, min(limit, 5000)),),
            ).fetchall()
        return [{**dict(r), "query_masked": mask_sensitive_text(r["query_masked"])} for r in rows]

    def get_runtime_setting(self, key: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM runtime_settings WHERE key = ?", (key,)).fetchone()
        return dict(row) if row else None

    def set_runtime_setting(self, key: str, value_json: str, updated_by: str = "") -> dict[str, Any]:
        now = _utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO runtime_settings (key, value_json, updated_at, updated_by)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value_json = excluded.value_json,
                    updated_at = excluded.updated_at,
                    updated_by = excluded.updated_by
                """,
                (key, value_json, now, updated_by),
            )
        return {"key": key, "value_json": value_json, "updated_at": now, "updated_by": updated_by}

    def delete_runtime_setting(self, key: str) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM runtime_settings WHERE key = ?", (key,))

    def create_doc_job(
        self,
        *,
        filename: str,
        stored_name: str,
        file_ext: str,
        file_size: int,
        char_count: int,
        page_count: int,
        content_text: str,
        chunk_mode: str,
        segment_count: int,
        chunks_preview_json: str,
        ai_doc_type: str,
        ai_tier: str,
        ai_summary: str,
        ai_reason: str,
        ai_confidence: str,
        ai_source: str,
        overlap_report_json: str = "{}",
        created_by: str,
    ) -> dict[str, Any]:
        job_id = f"doc_{uuid.uuid4().hex[:10]}"
        created_at = _utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO doc_ingest_jobs (
                    id, filename, stored_name, file_ext, file_size, char_count, page_count,
                    content_text, chunk_mode, segment_count, chunks_preview_json,
                    ai_doc_type, ai_tier, ai_summary, ai_reason, ai_confidence, ai_source,
                    final_doc_type, final_tier, overlap_report_json, status, created_by, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending_review', ?, ?)
                """,
                (
                    job_id,
                    filename,
                    stored_name,
                    file_ext,
                    file_size,
                    char_count,
                    page_count,
                    content_text,
                    chunk_mode,
                    segment_count,
                    chunks_preview_json,
                    ai_doc_type,
                    ai_tier,
                    ai_summary,
                    ai_reason,
                    ai_confidence,
                    ai_source,
                    ai_doc_type,
                    ai_tier,
                    overlap_report_json,
                    created_by,
                    created_at,
                ),
            )
        return self.get_doc_job(job_id) or {}

    def find_pending_doc_job_by_stored_name(self, stored_name: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM doc_ingest_jobs
                WHERE stored_name = ? AND status IN ('pending_review', 'failed')
                ORDER BY created_at DESC, rowid DESC
                LIMIT 1
                """,
                (stored_name,),
            ).fetchone()
        if not row:
            return None
        rec = dict(row)
        rec.pop("content_text", None)
        return rec

    def replace_pending_doc_job(
        self,
        job_id: str,
        *,
        filename: str,
        file_ext: str,
        file_size: int,
        char_count: int,
        page_count: int,
        content_text: str,
        chunk_mode: str,
        segment_count: int,
        chunks_preview_json: str,
        ai_doc_type: str,
        ai_tier: str,
        ai_summary: str,
        ai_reason: str,
        ai_confidence: str,
        ai_source: str,
        overlap_report_json: str = "{}",
        created_by: str,
    ) -> dict[str, Any] | None:
        created_at = _utc_now_iso()
        with self._connect() as conn:
            cur = conn.execute(
                """
                UPDATE doc_ingest_jobs
                SET filename = ?, file_ext = ?, file_size = ?, char_count = ?, page_count = ?,
                    content_text = ?, chunk_mode = ?, segment_count = ?, chunks_preview_json = ?,
                    ai_doc_type = ?, ai_tier = ?, ai_summary = ?, ai_reason = ?, ai_confidence = ?, ai_source = ?,
                    final_doc_type = ?, final_tier = ?, overlap_report_json = ?,
                    dedup_mode = 'keep_all', drop_indices_json = '[]',
                    effective_date = '', priority_mode = 0, superseded_doc = '', dedup_dropped = 0,
                    status = 'pending_review', error_message = '',
                    created_by = ?, created_at = ?
                WHERE id = ? AND status IN ('pending_review', 'failed')
                """,
                (
                    filename,
                    file_ext,
                    file_size,
                    char_count,
                    page_count,
                    content_text,
                    chunk_mode,
                    segment_count,
                    chunks_preview_json,
                    ai_doc_type,
                    ai_tier,
                    ai_summary,
                    ai_reason,
                    ai_confidence,
                    ai_source,
                    ai_doc_type,
                    ai_tier,
                    overlap_report_json,
                    created_by,
                    created_at,
                    job_id,
                ),
            )
            if cur.rowcount == 0:
                return None
        return self.get_doc_job(job_id)

    def get_doc_job(self, job_id: str, *, include_content: bool = False) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM doc_ingest_jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            return None
        rec = dict(row)
        if not include_content:
            rec.pop("content_text", None)
        return rec

    def list_doc_jobs(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, filename, stored_name, file_ext, file_size, char_count, page_count,
                       chunk_mode, segment_count, chunks_preview_json,
                       ai_doc_type, ai_tier, ai_summary, ai_reason, ai_confidence, ai_source,
                       final_doc_type, final_tier, status, dify_document_id, dify_batch,
                       completed_segments, total_segments, error_message,
                       overlap_report_json, dedup_mode, drop_indices_json, effective_date, priority_mode,
                       superseded_doc, dedup_dropped,
                       created_by, created_at, imported_by, imported_at
                FROM doc_ingest_jobs
                ORDER BY created_at DESC, rowid DESC
                LIMIT ?
                """,
                (max(1, min(limit, 200)),),
            ).fetchall()
        return [dict(r) for r in rows]

    def update_doc_job_preview(
        self,
        job_id: str,
        *,
        chunk_mode: str,
        segment_count: int,
        chunks_preview_json: str,
        final_tier: str | None = None,
        dedup_mode: str | None = None,
        drop_indices_json: str | None = None,
        overlap_report_json: str | None = None,
    ) -> dict[str, Any] | None:
        sets = ["chunk_mode = ?", "segment_count = ?", "chunks_preview_json = ?"]
        params: list[Any] = [chunk_mode, segment_count, chunks_preview_json]
        if final_tier is not None:
            sets.append("final_tier = ?")
            params.append(final_tier)
        if dedup_mode is not None:
            sets.append("dedup_mode = ?")
            params.append(dedup_mode)
        if drop_indices_json is not None:
            sets.append("drop_indices_json = ?")
            params.append(drop_indices_json)
        if overlap_report_json is not None:
            sets.append("overlap_report_json = ?")
            params.append(overlap_report_json)
        params.append(job_id)
        with self._connect() as conn:
            cur = conn.execute(
                f"""
                UPDATE doc_ingest_jobs
                SET {', '.join(sets)}
                WHERE id = ? AND status IN ('pending_review', 'failed')
                """,
                params,
            )
            if cur.rowcount == 0:
                return None
        return self.get_doc_job(job_id)

    def update_doc_job_import(
        self,
        job_id: str,
        *,
        final_doc_type: str,
        final_tier: str,
        chunk_mode: str,
        status: str,
        dify_document_id: str = "",
        dify_batch: str = "",
        completed_segments: int = 0,
        total_segments: int = 0,
        error_message: str = "",
        dedup_mode: str = "keep_all",
        effective_date: str = "",
        priority_mode: bool = False,
        superseded_doc: str = "",
        dedup_dropped: int = 0,
        imported_by: str = "",
    ) -> dict[str, Any] | None:
        now = _utc_now_iso()
        with self._connect() as conn:
            cur = conn.execute(
                """
                UPDATE doc_ingest_jobs
                SET final_doc_type = ?, final_tier = ?, chunk_mode = ?, status = ?,
                    dify_document_id = ?, dify_batch = ?,
                    completed_segments = ?, total_segments = ?, error_message = ?,
                    dedup_mode = ?, effective_date = ?, priority_mode = ?,
                    superseded_doc = ?, dedup_dropped = ?,
                    imported_by = ?, imported_at = ?
                WHERE id = ?
                """,
                (
                    final_doc_type,
                    final_tier,
                    chunk_mode,
                    status,
                    dify_document_id,
                    dify_batch,
                    completed_segments,
                    total_segments,
                    error_message,
                    dedup_mode,
                    effective_date,
                    1 if priority_mode else 0,
                    superseded_doc,
                    int(dedup_dropped),
                    imported_by,
                    now,
                    job_id,
                ),
            )
            if cur.rowcount == 0:
                return None
        return self.get_doc_job(job_id)

    def update_doc_job_sync(
        self,
        job_id: str,
        *,
        status: str,
        completed_segments: int,
        total_segments: int,
        error_message: str = "",
    ) -> dict[str, Any] | None:
        with self._connect() as conn:
            cur = conn.execute(
                """
                UPDATE doc_ingest_jobs
                SET status = ?, completed_segments = ?, total_segments = ?, error_message = ?
                WHERE id = ?
                """,
                (status, completed_segments, total_segments, error_message, job_id),
            )
            if cur.rowcount == 0:
                return None
        return self.get_doc_job(job_id)

    def delete_doc_job(self, job_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM doc_ingest_jobs WHERE id = ? AND status IN ('pending_review', 'failed')",
                (job_id,),
            )
        return cur.rowcount > 0

    def mark_doc_jobs_deleted(self, stored_name: str, final_tier: str, *, deleted_by: str) -> int:
        now = _utc_now_iso()
        note = f"已由 {deleted_by} 于 {now[:16].replace('T', ' ')} UTC 删除并归档"
        with self._connect() as conn:
            cur = conn.execute(
                """
                UPDATE doc_ingest_jobs
                SET status = 'deleted', error_message = ?
                WHERE stored_name = ? AND final_tier = ? AND status IN ('indexing', 'completed')
                """,
                (note, stored_name, final_tier),
            )
        return cur.rowcount
