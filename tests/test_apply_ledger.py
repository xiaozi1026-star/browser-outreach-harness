"""Tests for cross-session SQLite + JSONL idempotent application ledger."""

from __future__ import annotations

import json
from pathlib import Path

from scripts.apply_ledger import ApplyLedger, LedgerEntry


def test_ledger_idempotency_job_id_and_role_fingerprint(tmp_path: Path) -> None:
    db_path = tmp_path / "ledger.sqlite"
    t0 = 1_765_000_000.0

    ledger = ApplyLedger(db_path, reapply_cooldown_days=30, max_same_company_per_day=2)
    assert ledger.check_eligibility("job_1", "深穹智能", "AI Agent工程师", "上海", "林女士", now_ts=t0).eligible

    ledger.record(
        LedgerEntry(
            job_id="job_1",
            company="深穹智能",
            job_title="AI Agent工程师",
            city="上海",
            recruiter_name="林女士",
            status="APPLIED",
            match_score=89.5,
            resume_pdf_name="张明-AI_Agent工程师-3年.pdf",
        ),
        now_ts=t0,
    )

    # Re-open ledger from disk to verify cross-session persistence
    ledger2 = ApplyLedger(db_path, reapply_cooldown_days=30, max_same_company_per_day=2)

    dup_id = ledger2.check_eligibility("job_1", "深穹智能", "AI Agent工程师", "上海", "林女士", now_ts=t0 + 600)
    assert dup_id.eligible is False
    assert dup_id.reason_code == "DUPLICATE_JOB_ID"

    # Different job_id but identical normalized (company, title, city, recruiter) within 30 days
    dup_fp = ledger2.check_eligibility("job_1_repost", "深穹智能 ", "AI Agent 工程师", "上海", "林女士", now_ts=t0 + 86400 * 5)
    assert dup_fp.eligible is False
    assert dup_fp.reason_code == "DUPLICATE_ROLE_FINGERPRINT"

    # After 31 days cooldown expires -> eligible again
    after_cooldown = ledger2.check_eligibility("job_1_repost", "深穹智能", "AI Agent工程师", "上海", "林女士", now_ts=t0 + 86400 * 31)
    assert after_cooldown.eligible is True


def test_same_company_daily_cap_and_skip_summary(tmp_path: Path) -> None:
    db_path = tmp_path / "ledger.sqlite"
    jsonl_path = tmp_path / "ledger.jsonl"
    t0 = 1_765_000_000.0

    ledger = ApplyLedger(db_path, jsonl_path=jsonl_path, max_same_company_per_day=2)
    ledger.record(LedgerEntry("j1", "星辰科技", "Backend Engineer", "APPLIED", 84.0, city="上海"), now_ts=t0)
    ledger.record(LedgerEntry("j2", "星辰科技", "Agent Engineer", "APPLIED", 88.0, city="上海"), now_ts=t0 + 120)
    ledger.record(LedgerEntry("j3", "星辰科技", "Sales Manager", "SKIPPED_LOW_MATCH", 22.0, city="上海"), now_ts=t0 + 240)

    cap_check = ledger.check_eligibility("j4", "星辰科技", "Platform Engineer", "上海", now_ts=t0 + 360)
    assert cap_check.eligible is False
    assert cap_check.reason_code == "COMPANY_DAILY_CAP_REACHED"
    assert cap_check.company_applied_today == 2

    summary = ledger.get_summary(now_ts=t0 + 400)
    assert summary["total_evaluated"] == 3
    assert summary["total_outreach"] == 2
    assert summary["today_outreach"] == 2
    assert summary["avg_outreach_match_score"] == 86.0
    assert summary["selectivity_skip_rate"] == round(1 - 2 / 3, 4)

    lines = [json.loads(line) for line in jsonl_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(lines) == 3
