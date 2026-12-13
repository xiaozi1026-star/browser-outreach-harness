"""Cross-session idempotent job application ledger backed by SQLite (WAL) + JSONL audit log.

Prevents:
1. Duplicate greetings to the exact same chat-first outreach platform `job_id`.
2. Duplicate outreach to the same normalized (company, role title, city, recruiter) within
   a configurable cooldown window (`reapply_cooldown_days`, default 30 days).
3. Over-applying to too many openings inside the same company on a single day
   (`max_same_company_per_day`, default 2), protecting candidate professionalism.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import time
from typing import Any, Literal

LedgerStatus = Literal[
    "APPLIED",
    "SKIPPED_LOW_MATCH",
    "SKIPPED_BLACKLIST",
    "SKIPPED_DUPLICATE",
    "HALTED_CHALLENGE",
    "HR_REPLIED",
    "PDF_SENT",
]


def normalize_token(text: str) -> str:
    """Normalize company/title/city tokens for deterministic deduplication."""
    cleaned = re.sub(r"\s+", "", (text or "").strip().lower())
    cleaned = re.sub(r"[（）()【】\[\]·•\-_/\\|,:：，。]", "", cleaned)
    return cleaned


def build_role_fingerprint(
    company: str,
    job_title: str,
    city: str = "",
    recruiter_name: str = "",
) -> str:
    """Create a stable SHA-256 fingerprint for (company, job_title, city, recruiter_name)."""
    payload = "|".join(
        [
            normalize_token(company),
            normalize_token(job_title),
            normalize_token(city),
            normalize_token(recruiter_name),
        ]
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]


@dataclass
class DedupCheckResult:
    """Result of checking whether a job/company is eligible for outreach."""

    eligible: bool
    reason_code: Literal[
        "ELIGIBLE",
        "DUPLICATE_JOB_ID",
        "DUPLICATE_ROLE_FINGERPRINT",
        "COMPANY_DAILY_CAP_REACHED",
    ]
    message: str
    existing_status: str = ""
    existing_recorded_at: str = ""
    company_applied_today: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class LedgerEntry:
    """Structured record of an evaluated or contacted job posting."""

    job_id: str
    company: str
    job_title: str
    status: LedgerStatus
    match_score: float = 0.0
    city: str = ""
    salary_text: str = ""
    recruiter_name: str = ""
    recruiter_title: str = ""
    greeting_preview: str = ""
    resume_pdf_name: str = ""
    resume_png_name: str = ""
    job_url: str = ""
    notes: str = ""


class ApplyLedger:
    """Power-loss-safe SQLite + append-only JSONL ledger for cross-session idempotency."""

    def __init__(
        self,
        db_path: str | Path,
        jsonl_path: str | Path | None = None,
        reapply_cooldown_days: int = 30,
        max_same_company_per_day: int = 2,
    ) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.jsonl_path = (
            Path(jsonl_path)
            if jsonl_path is not None
            else self.db_path.with_suffix(".jsonl")
        )
        self.reapply_cooldown_days = max(1, int(reapply_cooldown_days))
        self.max_same_company_per_day = max(1, int(max_same_company_per_day))
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS job_ledger (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_id TEXT NOT NULL UNIQUE,
                    role_fingerprint TEXT NOT NULL,
                    company TEXT NOT NULL,
                    company_norm TEXT NOT NULL,
                    job_title TEXT NOT NULL,
                    city TEXT NOT NULL DEFAULT '',
                    salary_text TEXT NOT NULL DEFAULT '',
                    recruiter_name TEXT NOT NULL DEFAULT '',
                    recruiter_title TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL,
                    match_score REAL NOT NULL DEFAULT 0.0,
                    greeting_preview TEXT NOT NULL DEFAULT '',
                    resume_pdf_name TEXT NOT NULL DEFAULT '',
                    resume_png_name TEXT NOT NULL DEFAULT '',
                    job_url TEXT NOT NULL DEFAULT '',
                    notes TEXT NOT NULL DEFAULT '',
                    recorded_ts REAL NOT NULL,
                    recorded_iso TEXT NOT NULL,
                    local_date TEXT NOT NULL
                );
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_ledger_fingerprint ON job_ledger(role_fingerprint);"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_ledger_company_date ON job_ledger(company_norm, local_date, status);"
            )

    @staticmethod
    def _local_date_str(ts: float) -> str:
        return datetime.fromtimestamp(ts).astimezone().strftime("%Y-%m-%d")

    def check_eligibility(
        self,
        job_id: str,
        company: str,
        job_title: str,
        city: str = "",
        recruiter_name: str = "",
        now_ts: float | None = None,
    ) -> DedupCheckResult:
        """Check whether a job posting has already been contacted/evaluated or hits company cap."""
        now = float(now_ts if now_ts is not None else time.time())
        clean_job_id = job_id.strip()
        if not clean_job_id:
            raise ValueError("job_id must not be empty.")
        company_norm = normalize_token(company)
        fingerprint = build_role_fingerprint(company, job_title, city, recruiter_name)
        local_date = self._local_date_str(now)
        cooldown_cutoff = now - (self.reapply_cooldown_days * 86400.0)

        outreach_statuses = ("APPLIED", "HR_REPLIED", "PDF_SENT")

        with self._connect() as conn:
            row_by_id = conn.execute(
                "SELECT status, recorded_iso FROM job_ledger WHERE job_id = ? LIMIT 1;",
                (clean_job_id,),
            ).fetchone()
            if row_by_id is not None:
                return DedupCheckResult(
                    eligible=False,
                    reason_code="DUPLICATE_JOB_ID",
                    message=f"job_id '{clean_job_id}' already exists in ledger (status={row_by_id['status']}).",
                    existing_status=str(row_by_id["status"]),
                    existing_recorded_at=str(row_by_id["recorded_iso"]),
                )

            row_by_fp = conn.execute(
                """
                SELECT job_id, status, recorded_iso
                FROM job_ledger
                WHERE role_fingerprint = ?
                  AND status IN ('APPLIED', 'HR_REPLIED', 'PDF_SENT')
                  AND recorded_ts >= ?
                ORDER BY recorded_ts DESC
                LIMIT 1;
                """,
                (fingerprint, cooldown_cutoff),
            ).fetchone()
            if row_by_fp is not None:
                return DedupCheckResult(
                    eligible=False,
                    reason_code="DUPLICATE_ROLE_FINGERPRINT",
                    message=(
                        f"Identical role fingerprint for '{company} - {job_title}' was already "
                        f"contacted within {self.reapply_cooldown_days} days (job_id={row_by_fp['job_id']})."
                    ),
                    existing_status=str(row_by_fp["status"]),
                    existing_recorded_at=str(row_by_fp["recorded_iso"]),
                )

            company_today_row = conn.execute(
                f"""
                SELECT COUNT(*) AS cnt
                FROM job_ledger
                WHERE company_norm = ?
                  AND local_date = ?
                  AND status IN ({",".join("?" for _ in outreach_statuses)});
                """,
                (company_norm, local_date, *outreach_statuses),
            ).fetchone()
            company_today = int(company_today_row["cnt"]) if company_today_row else 0
            if company_norm and company_today >= self.max_same_company_per_day:
                return DedupCheckResult(
                    eligible=False,
                    reason_code="COMPANY_DAILY_CAP_REACHED",
                    message=(
                        f"Already contacted {company_today} role(s) at '{company}' today "
                        f"(max_same_company_per_day={self.max_same_company_per_day}). Skipping to avoid spam."
                    ),
                    company_applied_today=company_today,
                )

        return DedupCheckResult(
            eligible=True,
            reason_code="ELIGIBLE",
            message="Role is fresh and within per-company daily outreach limit.",
            company_applied_today=company_today,
        )

    def record(
        self,
        entry: LedgerEntry,
        now_ts: float | None = None,
    ) -> dict[str, Any]:
        """Upsert a job evaluation/application into SQLite and append to the JSONL audit log."""
        now = float(now_ts if now_ts is not None else time.time())
        iso_now = datetime.fromtimestamp(now, tz=timezone.utc).isoformat()
        local_date = self._local_date_str(now)
        clean_job_id = entry.job_id.strip()
        if not clean_job_id:
            raise ValueError("entry.job_id must not be empty.")
        company_norm = normalize_token(entry.company)
        fingerprint = build_role_fingerprint(
            entry.company, entry.job_title, entry.city, entry.recruiter_name
        )
        greeting_snippet = (entry.greeting_preview or "").strip()[:200]

        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO job_ledger (
                    job_id, role_fingerprint, company, company_norm, job_title,
                    city, salary_text, recruiter_name, recruiter_title, status,
                    match_score, greeting_preview, resume_pdf_name, resume_png_name,
                    job_url, notes, recorded_ts, recorded_iso, local_date
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(job_id) DO UPDATE SET
                    status = excluded.status,
                    match_score = excluded.match_score,
                    greeting_preview = CASE
                        WHEN excluded.greeting_preview != '' THEN excluded.greeting_preview
                        ELSE job_ledger.greeting_preview
                    END,
                    resume_pdf_name = CASE
                        WHEN excluded.resume_pdf_name != '' THEN excluded.resume_pdf_name
                        ELSE job_ledger.resume_pdf_name
                    END,
                    resume_png_name = CASE
                        WHEN excluded.resume_png_name != '' THEN excluded.resume_png_name
                        ELSE job_ledger.resume_png_name
                    END,
                    notes = CASE
                        WHEN excluded.notes != '' THEN excluded.notes
                        ELSE job_ledger.notes
                    END,
                    recorded_ts = excluded.recorded_ts,
                    recorded_iso = excluded.recorded_iso,
                    local_date = excluded.local_date;
                """,
                (
                    clean_job_id,
                    fingerprint,
                    entry.company.strip(),
                    company_norm,
                    entry.job_title.strip(),
                    entry.city.strip(),
                    entry.salary_text.strip(),
                    entry.recruiter_name.strip(),
                    entry.recruiter_title.strip(),
                    entry.status,
                    float(entry.match_score),
                    greeting_snippet,
                    entry.resume_pdf_name.strip(),
                    entry.resume_png_name.strip(),
                    entry.job_url.strip(),
                    entry.notes.strip(),
                    now,
                    iso_now,
                    local_date,
                ),
            )

        audit_event = {
            "recorded_iso": iso_now,
            "local_date": local_date,
            "role_fingerprint": fingerprint,
            **asdict(entry),
            "greeting_preview": greeting_snippet,
        }
        self.jsonl_path.parent.mkdir(parents=True, exist_ok=True)
        with self.jsonl_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(audit_event, ensure_ascii=False) + "\n")

        return audit_event

    def get_summary(self, now_ts: float | None = None) -> dict[str, Any]:
        """Return aggregate ledger statistics for daily reporting and selectivity monitoring."""
        now = float(now_ts if now_ts is not None else time.time())
        today = self._local_date_str(now)
        with self._connect() as conn:
            total_rows = conn.execute("SELECT COUNT(*) AS cnt FROM job_ledger;").fetchone()["cnt"]
            by_status_rows = conn.execute(
                "SELECT status, COUNT(*) AS cnt FROM job_ledger GROUP BY status;"
            ).fetchall()
            status_counts = {str(r["status"]): int(r["cnt"]) for r in by_status_rows}

            today_applied = conn.execute(
                """
                SELECT COUNT(*) AS cnt
                FROM job_ledger
                WHERE local_date = ?
                  AND status IN ('APPLIED', 'HR_REPLIED', 'PDF_SENT');
                """,
                (today,),
            ).fetchone()["cnt"]

            avg_score_row = conn.execute(
                """
                SELECT AVG(match_score) AS avg_score
                FROM job_ledger
                WHERE status IN ('APPLIED', 'HR_REPLIED', 'PDF_SENT');
                """
            ).fetchone()
            avg_applied_score = (
                round(float(avg_score_row["avg_score"]), 2)
                if avg_score_row and avg_score_row["avg_score"] is not None
                else 0.0
            )

        total_outreach = (
            status_counts.get("APPLIED", 0)
            + status_counts.get("HR_REPLIED", 0)
            + status_counts.get("PDF_SENT", 0)
        )
        selectivity_skip_rate = (
            round(1.0 - (total_outreach / total_rows), 4) if total_rows > 0 else 0.0
        )
        return {
            "total_evaluated": int(total_rows),
            "total_outreach": int(total_outreach),
            "today_outreach": int(today_applied),
            "avg_outreach_match_score": avg_applied_score,
            "selectivity_skip_rate": selectivity_skip_rate,
            "status_breakdown": status_counts,
        }
