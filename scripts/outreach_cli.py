"""Unified deterministic CLI entry point for browser-outreach-harness (v1.0.0).

Every subcommand emits clean, machine-parseable JSON to stdout and returns a clear
exit code (`0` on pass/allowed, `2` on deterministic gate/circuit block, `1` on error)
so any AI coding/browser agent can orchestrate unattended chat-first outreach platform workflows safely.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys
import time
from typing import Any

_REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from scripts.apply_ledger import ApplyLedger, LedgerEntry
from scripts.audit_guard import run_full_pre_send_audit, validate_short_filename
from scripts.job_scorer import CandidatePreferences, JobPosting, score_job_posting
from scripts.pacing_engine import PacingConfig, PacingEngine


def _read_json(path: str | Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _print_json(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def _load_pacing_engine(args: argparse.Namespace) -> PacingEngine:
    cfg_kwargs: dict[str, Any] = {}
    if getattr(args, "config", None):
        raw = _read_json(args.config)
        pacing_raw = raw.get("pacing", raw)
        for key in PacingConfig.__dataclass_fields__:
            if key in pacing_raw:
                cfg_kwargs[key] = pacing_raw[key]
    if getattr(args, "warmup", False):
        cfg_kwargs["warmup_mode"] = True
    return PacingEngine(state_path=args.state, config=PacingConfig(**cfg_kwargs))


def _build_candidate_preferences(prefs_raw: dict[str, Any]) -> CandidatePreferences:
    matching_raw = prefs_raw.get("matching", prefs_raw)
    return CandidatePreferences(
        target_cities=list(matching_raw.get("target_cities", [])),
        min_monthly_salary_k=int(matching_raw.get("min_monthly_salary_k", 0)),
        min_daily_salary_rmb=int(matching_raw.get("min_daily_salary_rmb", 0)),
        reject_outsourcing=bool(matching_raw.get("reject_outsourcing", True)),
        reject_pure_annotation=bool(matching_raw.get("reject_pure_annotation", False)),
        enable_synonyms=bool(matching_raw.get("enable_synonyms", True)),
        blacklisted_companies=list(matching_raw.get("blacklisted_companies", [])),
        blacklisted_keywords=list(matching_raw.get("blacklisted_keywords", [])),
        must_have_any_keywords=list(matching_raw.get("must_have_any_keywords", [])),
        core_skills=list(matching_raw.get("core_skills", [])),
        bonus_skills=list(matching_raw.get("bonus_skills", [])),
        target_role_keywords=list(matching_raw.get("target_role_keywords", [])),
        min_match_score=float(matching_raw.get("min_match_score", 75.0)),
    )


def _load_ledger(args: argparse.Namespace) -> ApplyLedger:
    return ApplyLedger(
        db_path=args.db,
        reapply_cooldown_days=getattr(args, "cooldown_days", 30),
        max_same_company_per_day=getattr(args, "max_company_per_day", 2),
    )


def cmd_preflight(args: argparse.Namespace) -> int:
    engine = _load_pacing_engine(args)
    verdict = engine.check_preflight()
    _print_json(verdict.to_dict())
    return 0 if verdict.allowed else 2


def cmd_plan_pace(args: argparse.Namespace) -> int:
    engine = _load_pacing_engine(args)
    jd_input: str | int = args.jd_chars
    if args.jd_file:
        jd_input = Path(args.jd_file).read_text(encoding="utf-8")
    plan = engine.plan_interaction(
        jd_text_or_length=jd_input,
        match_score=args.score,
        will_send_image=not args.no_image,
        compute_elapsed_sec=args.compute_elapsed,
        direct_url_mode=args.direct_url,
    )
    _print_json(plan.to_dict())
    return 0 if plan.decision != "BLOCKED_CIRCUIT_OR_QUOTA" else 2


def cmd_record_pace(args: argparse.Namespace) -> int:
    engine = _load_pacing_engine(args)
    res = engine.record_action(
        action_type=args.action,
        took_micro_break=args.micro_break,
    )
    _print_json(res)
    return 0


def cmd_trip_challenge(args: argparse.Namespace) -> int:
    engine = _load_pacing_engine(args)
    res = engine.trip_security_challenge(reason=args.reason, page_url=args.url)
    _print_json(res)
    return 2


def cmd_reset_challenge(args: argparse.Namespace) -> int:
    engine = _load_pacing_engine(args)
    res = engine.reset_security_challenge(operator_note=args.note)
    _print_json(res)
    return 0


def cmd_score_jd(args: argparse.Namespace) -> int:
    prefs = _build_candidate_preferences(_read_json(args.prefs))
    job_raw = _read_json(args.job)
    job = JobPosting(
        job_id=str(job_raw["job_id"]),
        company=str(job_raw["company"]),
        job_title=str(job_raw["job_title"]),
        city=str(job_raw.get("city", "")),
        salary_text=str(job_raw.get("salary_text", "")),
        jd_text=str(job_raw.get("jd_text", "")),
        hr_active_hint=str(job_raw.get("hr_active_hint", "")),
    )
    result = score_job_posting(job, prefs, semantic_bonus=args.semantic_bonus)
    _print_json(result.to_dict())
    return 0 if result.passed_threshold else 2


def cmd_ledger_check(args: argparse.Namespace) -> int:
    ledger = _load_ledger(args)
    res = ledger.check_eligibility(
        job_id=args.job_id,
        company=args.company,
        job_title=args.title,
        city=args.city,
        recruiter_name=args.recruiter,
    )
    _print_json(res.to_dict())
    return 0 if res.eligible else 2


def cmd_ledger_record(args: argparse.Namespace) -> int:
    ledger = _load_ledger(args)
    entry = LedgerEntry(
        job_id=args.job_id,
        company=args.company,
        job_title=args.title,
        status=args.status,
        match_score=args.score,
        city=args.city,
        salary_text=args.salary,
        recruiter_name=args.recruiter,
        greeting_preview=args.greeting,
        resume_pdf_name=args.pdf_name,
        resume_png_name=args.png_name,
        job_url=args.url,
        notes=args.notes,
    )
    res = ledger.record(entry)
    _print_json(res)
    return 0


def cmd_ledger_summary(args: argparse.Namespace) -> int:
    ledger = _load_ledger(args)
    _print_json(ledger.get_summary())
    return 0


def cmd_render_resume(args: argparse.Namespace) -> int:
    from scripts.resume_renderer import render_tailored_resume_bundle

    master = _read_json(args.master)
    tailor = _read_json(args.tailor)
    res = render_tailored_resume_bundle(
        master_profile=master,
        tailor_spec=tailor,
        output_dir=args.out_dir,
        dpi=args.dpi,
        stage_dir=args.stage_dir,
        stage_slug=args.stage_slug,
    )
    _print_json(res.to_dict())
    return 0 if res.audit_passed else 2


def cmd_audit_send(args: argparse.Namespace) -> int:
    from scripts.resume_renderer import apply_tailor_spec

    tailor = _read_json(args.tailor)
    master = _read_json(args.master) if args.master else None
    tailored_profile = apply_tailor_spec(master, tailor) if master is not None else None
    jd_text = (
        Path(args.jd_file).read_text(encoding="utf-8")
        if args.jd_file
        else str(tailor.get("jd_text", ""))
    )
    greeting = (
        Path(args.greeting_file).read_text(encoding="utf-8")
        if args.greeting_file
        else str(tailor.get("greeting_text", ""))
    )

    report = run_full_pre_send_audit(
        target_company=str(tailor.get("target_company", "")),
        greeting_text=greeting,
        tailored_role_title=str(tailor.get("target_role", "")),
        tailored_summary=str(tailor.get("tailored_summary", "")),
        jd_text=jd_text,
        pdf_path=args.pdf,
        png_path=args.png,
        master_profile=master,
        tailored_profile=tailored_profile,
        allowlisted_terms=list(tailor.get("allowlisted_terms", [])),
    )
    _print_json(report.to_dict())
    return 0 if report.passed else 2


def cmd_prepare_wave(args: argparse.Namespace) -> int:
    """Batch-validate, render, audit, stage, and compute adaptive pacing for a multi-job wave."""
    from scripts.resume_renderer import apply_tailor_spec, render_tailored_resume_bundle

    t_wave_start = time.perf_counter()
    prefs_raw = _read_json(args.config)
    prefs = _build_candidate_preferences(prefs_raw)
    engine = _load_pacing_engine(args)
    ledger_cfg = prefs_raw.get("ledger", {})
    ledger = ApplyLedger(
        db_path=args.db,
        reapply_cooldown_days=int(ledger_cfg.get("reapply_cooldown_days", 30)),
        max_same_company_per_day=int(ledger_cfg.get("max_same_company_per_day", 2)),
    )
    master = _read_json(args.master)
    manifest = _read_json(args.manifest)
    items = manifest.get("items", manifest) if isinstance(manifest, dict) else manifest

    preflight = engine.check_preflight()
    if not preflight.allowed:
        _print_json({"wave_ready": False, "preflight": preflight.to_dict(), "items": []})
        return 2

    remaining_budget = min(
        preflight.daily_limit - preflight.daily_used,
        preflight.hourly_limit - preflight.hourly_used,
        preflight.burst_15m_limit - preflight.burst_15m_used,
    )

    prepared_items: list[dict[str, Any]] = []
    ready_count = 0

    for idx, item in enumerate(items, start=1):
        t_item_start = time.perf_counter()
        job_raw = item["job"]
        tailor = item.get("tailor", {})
        sem_bonus = float(item.get("semantic_bonus", 0.0))
        slug = str(item.get("slug") or f"wave_{idx:02d}")

        job = JobPosting(
            job_id=str(job_raw["job_id"]),
            company=str(job_raw["company"]),
            job_title=str(job_raw["job_title"]),
            city=str(job_raw.get("city", "")),
            salary_text=str(job_raw.get("salary_text", "")),
            jd_text=str(job_raw.get("jd_text", "")),
            hr_active_hint=str(job_raw.get("hr_active_hint", "")),
        )

        dedup = ledger.check_eligibility(
            job_id=job.job_id,
            company=job.company,
            job_title=job.job_title,
            city=job.city,
            recruiter_name=str(job_raw.get("recruiter_name", "")),
        )
        if not dedup.eligible:
            prepared_items.append(
                {
                    "slug": slug,
                    "job_id": job.job_id,
                    "company": job.company,
                    "action": "SKIP_DUPLICATE",
                    "reason": dedup.message,
                }
            )
            continue

        score_res = score_job_posting(job, prefs, semantic_bonus=sem_bonus)
        if not score_res.passed_threshold:
            pace_skip = engine.plan_interaction(
                jd_text_or_length=job.jd_text,
                match_score=score_res.match_score,
                will_send_image=False,
                direct_url_mode=True,
            )
            prepared_items.append(
                {
                    "slug": slug,
                    "job_id": job.job_id,
                    "company": job.company,
                    "action": "SKIP_LOW_MATCH",
                    "match_score": score_res.match_score,
                    "reject_reasons": score_res.reject_reasons,
                    "pacing": pace_skip.to_dict(),
                }
            )
            continue

        if ready_count >= remaining_budget:
            prepared_items.append(
                {
                    "slug": slug,
                    "job_id": job.job_id,
                    "company": job.company,
                    "action": "DEFER_NEXT_WAVE",
                    "match_score": score_res.match_score,
                    "reason": f"Current wave quota budget ({remaining_budget}) filled.",
                }
            )
            continue

        item_out_dir = Path(args.out_dir) / slug
        ren = render_tailored_resume_bundle(
            master_profile=master,
            tailor_spec=tailor,
            output_dir=item_out_dir,
            dpi=args.dpi,
            stage_dir=args.stage_dir,
            stage_slug=slug,
        )
        tailored_profile = apply_tailor_spec(master, tailor)
        audit = run_full_pre_send_audit(
            target_company=str(tailor.get("target_company") or job.company),
            greeting_text=str(tailor.get("greeting_text", "")),
            tailored_role_title=str(tailor.get("target_role", "")),
            tailored_summary=str(tailor.get("tailored_summary", "")),
            jd_text=job.jd_text,
            pdf_path=ren.pdf_path,
            png_path=ren.png_path,
            master_profile=master,
            tailored_profile=tailored_profile,
            allowlisted_terms=list(tailor.get("allowlisted_terms", [])),
        )
        elapsed_sec = round(
            time.perf_counter() - t_item_start + float(args.llm_prep_credit_sec),
            2,
        )
        pace = engine.plan_interaction(
            jd_text_or_length=job.jd_text,
            match_score=score_res.match_score,
            will_send_image=True,
            compute_elapsed_sec=elapsed_sec,
            direct_url_mode=True,
        )

        if not audit.passed:
            prepared_items.append(
                {
                    "slug": slug,
                    "job_id": job.job_id,
                    "company": job.company,
                    "action": "BLOCKED_AUDIT_FAILURE",
                    "match_score": score_res.match_score,
                    "audit": audit.to_dict(),
                }
            )
            continue

        ready_count += 1
        prepared_items.append(
            {
                "slug": slug,
                "job_id": job.job_id,
                "job_url": str(job_raw.get("job_url", "")),
                "company": job.company,
                "job_title": job.job_title,
                "recruiter_name": str(job_raw.get("recruiter_name", "")),
                "action": "READY_TO_SEND",
                "match_score": score_res.match_score,
                "greeting_text": str(tailor.get("greeting_text", "")),
                "render": ren.to_dict(),
                "audit": audit.to_dict(),
                "pacing": pace.to_dict(),
            }
        )

    payload = {
        "wave_ready": ready_count > 0,
        "ready_to_send_count": ready_count,
        "total_items": len(items),
        "wave_prep_wall_sec": round(time.perf_counter() - t_wave_start, 3),
        "preflight": preflight.to_dict(),
        "items": prepared_items,
    }
    _print_json(payload)
    return 0 if ready_count > 0 else 2


def cmd_validate_filename(args: argparse.Namespace) -> int:
    report = validate_short_filename(args.filename)
    _print_json(report.to_dict())
    return 0 if report.passed else 2


def cmd_pii_scan(args: argparse.Namespace) -> int:
    """Scan repository files for accidental phone numbers, personal emails, IDs, or local home paths."""
    root = Path(args.root).resolve()
    patterns = {
        "CN_MOBILE_PHONE": re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)"),
        "CN_ID_CARD": re.compile(
            r"(?<!\d)[1-9]\d{5}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx](?!\d)"
        ),
        "EMAIL_ADDRESS": re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
        "USER_HOME_PATH": re.compile(
            r"(?:[A-Za-z]:\\+Users\\+[^\\/\s\"'`]+|[A-Za-z]:/+Users/+[^/\s\"'`]+|(?<![A-Za-z0-9_.])/(?:Users|home)/[^/\s\"'`]+)"
        ),
    }
    allowed_dummy_tokens = {
        "13800138000",
        "13900001234",
        "alex.chen@example.com",
        "zhangming@example.com",
        "opensource@users.noreply.github.com",
        "example@example.com",
    }
    skip_dirs = {".git", ".venv", "__pycache__", ".pytest_cache", "runtime", "output"}

    findings: list[dict[str, Any]] = []
    scanned_files = 0
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        if any(part in skip_dirs for part in path.parts):
            continue
        if path.name == "PROJECT_BRIEF.md":
            continue
        if path.suffix.lower() in {".png", ".jpg", ".jpeg", ".pdf", ".sqlite", ".db", ".lock"}:
            continue
        scanned_files += 1
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        rel = str(path.relative_to(root)).replace("\\", "/")
        for lineno, line in enumerate(text.splitlines(), start=1):
            if rel == "scripts/outreach_cli.py" and (
                "re.compile" in line or "USER_HOME_PATH" in line or "Users" in line
            ):
                continue
            for rule_name, regex in patterns.items():
                for match in regex.finditer(line):
                    val = match.group(0)
                    if (
                        val.lower() in allowed_dummy_tokens
                        or val.endswith("@example.com")
                        or val.endswith("@example.org")
                    ):
                        continue
                    findings.append(
                        {
                            "file": rel,
                            "line": lineno,
                            "rule": rule_name,
                            "match": val,
                        }
                    )

    payload = {
        "root": str(root),
        "scanned_files": scanned_files,
        "finding_count": len(findings),
        "passed": len(findings) == 0,
        "findings": findings,
    }
    _print_json(payload)
    return 0 if not findings else 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="outreach_cli",
        description="Deterministic safety, adaptive pacing, ledger, and resume rendering CLI for browser-outreach-harness.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_pre = sub.add_parser("preflight", help="Check circuit breaker and 15m/hourly/daily quotas.")
    p_pre.add_argument("--state", required=True, help="Path to pacing_state.json")
    p_pre.add_argument("--config", help="Optional preferences/config JSON")
    p_pre.add_argument("--warmup", action="store_true", help="Enable conservative new-account warmup limits")
    p_pre.set_defaults(func=cmd_preflight)

    p_plan = sub.add_parser("plan-pace", help="Compute adaptive log-normal dwell and overlap credit.")
    p_plan.add_argument("--state", required=True)
    p_plan.add_argument("--config", help="Optional preferences/config JSON")
    p_plan.add_argument("--warmup", action="store_true")
    p_plan.add_argument("--score", type=float, required=True, help="JD match score (0..100)")
    p_plan.add_argument("--jd-chars", type=int, default=600, help="JD length in chars if --jd-file omitted")
    p_plan.add_argument("--jd-file", help="Path to JD text file")
    p_plan.add_argument("--no-image", action="store_true", help="Skip image attach delay")
    p_plan.add_argument("--compute-elapsed", type=float, default=0.0, help="Wall-clock seconds already spent rendering/auditing")
    p_plan.add_argument("--direct-url", action="store_true", help="Direct URL wave mode (zero search-list QPS)")
    p_plan.set_defaults(func=cmd_plan_pace)

    p_rec = sub.add_parser("record-pace", help="Record completed view or apply action.")
    p_rec.add_argument("--state", required=True)
    p_rec.add_argument("--config")
    p_rec.add_argument("--warmup", action="store_true")
    p_rec.add_argument("--action", choices=["VIEW_SKIP", "APPLY_SUCCESS"], required=True)
    p_rec.add_argument("--micro-break", action="store_true", help="Reset fatigue counters after taking break")
    p_rec.set_defaults(func=cmd_record_pace)

    p_trip = sub.add_parser("trip-challenge", help="Open circuit breaker immediately on CAPTCHA/anomaly.")
    p_trip.add_argument("--state", required=True)
    p_trip.add_argument("--reason", required=True)
    p_trip.add_argument("--url", default="")
    p_trip.set_defaults(func=cmd_trip_challenge)

    p_reset = sub.add_parser("reset-challenge", help="Close circuit breaker after human resolution.")
    p_reset.add_argument("--state", required=True)
    p_reset.add_argument("--note", default="Human resolved verification in browser")
    p_reset.set_defaults(func=cmd_reset_challenge)

    p_score = sub.add_parser("score-jd", help="Evaluate JD against blacklists and synonym-aware skill fit.")
    p_score.add_argument("--prefs", required=True)
    p_score.add_argument("--job", required=True)
    p_score.add_argument("--semantic-bonus", type=float, default=0.0)
    p_score.set_defaults(func=cmd_score_jd)

    p_lchk = sub.add_parser("ledger-check", help="Check job/company dedup eligibility.")
    p_lchk.add_argument("--db", required=True)
    p_lchk.add_argument("--job-id", required=True)
    p_lchk.add_argument("--company", required=True)
    p_lchk.add_argument("--title", required=True)
    p_lchk.add_argument("--city", default="")
    p_lchk.add_argument("--recruiter", default="")
    p_lchk.add_argument("--cooldown-days", type=int, default=30)
    p_lchk.add_argument("--max-company-per-day", type=int, default=2)
    p_lchk.set_defaults(func=cmd_ledger_check)

    p_lrec = sub.add_parser("ledger-record", help="Persist job evaluation/application to SQLite+JSONL.")
    p_lrec.add_argument("--db", required=True)
    p_lrec.add_argument("--job-id", required=True)
    p_lrec.add_argument("--company", required=True)
    p_lrec.add_argument("--title", required=True)
    p_lrec.add_argument(
        "--status",
        choices=[
            "APPLIED",
            "SKIPPED_LOW_MATCH",
            "SKIPPED_BLACKLIST",
            "SKIPPED_DUPLICATE",
            "HALTED_CHALLENGE",
            "HR_REPLIED",
            "PDF_SENT",
        ],
        required=True,
    )
    p_lrec.add_argument("--score", type=float, default=0.0)
    p_lrec.add_argument("--city", default="")
    p_lrec.add_argument("--salary", default="")
    p_lrec.add_argument("--recruiter", default="")
    p_lrec.add_argument("--greeting", default="")
    p_lrec.add_argument("--pdf-name", default="")
    p_lrec.add_argument("--png-name", default="")
    p_lrec.add_argument("--url", default="")
    p_lrec.add_argument("--notes", default="")
    p_lrec.set_defaults(func=cmd_ledger_record)

    p_lsum = sub.add_parser("ledger-summary", help="Show aggregate outreach and skip-rate stats.")
    p_lsum.add_argument("--db", required=True)
    p_lsum.set_defaults(func=cmd_ledger_summary)

    p_ren = sub.add_parser("render-resume", help="Render single-page PDF + 300 DPI PNG + highlight card.")
    p_ren.add_argument("--master", required=True)
    p_ren.add_argument("--tailor", required=True)
    p_ren.add_argument("--out-dir", required=True)
    p_ren.add_argument("--dpi", type=int, default=300)
    p_ren.add_argument("--stage-dir", help="Optional browser upload staging directory")
    p_ren.add_argument("--stage-slug", default="", help="ASCII slug for staged upload filename")
    p_ren.set_defaults(func=cmd_render_resume)

    p_aud = sub.add_parser("audit-send", help="Run brand-leak, greeting, and rendered asset gates.")
    p_aud.add_argument("--tailor", required=True)
    p_aud.add_argument("--master")
    p_aud.add_argument("--jd-file")
    p_aud.add_argument("--greeting-file")
    p_aud.add_argument("--pdf")
    p_aud.add_argument("--png")
    p_aud.set_defaults(func=cmd_audit_send)

    p_wave = sub.add_parser("prepare-wave", help="Batch-score, render, audit, stage, and pace a wave of jobs.")
    p_wave.add_argument("--manifest", required=True, help="JSON file listing wave job+tailor items")
    p_wave.add_argument("--master", required=True)
    p_wave.add_argument("--config", required=True, help="Preferences/config JSON")
    p_wave.add_argument("--state", required=True)
    p_wave.add_argument("--db", required=True)
    p_wave.add_argument("--out-dir", required=True)
    p_wave.add_argument("--stage-dir", help="Optional browser upload staging directory")
    p_wave.add_argument("--dpi", type=int, default=300)
    p_wave.add_argument("--llm-prep-credit-sec", type=float, default=6.0, help="Estimated LLM tailoring seconds per job to credit against dwell")
    p_wave.set_defaults(func=cmd_prepare_wave)

    p_fn = sub.add_parser("validate-filename", help="Validate <=30 CJK-unit chat-first outreach platform filename.")
    p_fn.add_argument("filename")
    p_fn.set_defaults(func=cmd_validate_filename)

    p_pii = sub.add_parser("pii-scan", help="Scan workspace for accidental real PII leaks.")
    p_pii.add_argument("--root", default=".")
    p_pii.set_defaults(func=cmd_pii_scan)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
