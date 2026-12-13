"""Tests for log-normal pacing calculator and persistent circuit-breaker state machine."""

from __future__ import annotations

from pathlib import Path
import random
import statistics

import pytest

from scripts.pacing_engine import (
    HARD_MAX_DAILY_CAP,
    HARD_MAX_HOURLY_CAP,
    PacingConfig,
    PacingEngine,
    compute_reading_median_sec,
    sample_clipped_lognormal,
)


def test_lognormal_right_skewed_and_positive() -> None:
    rng = random.Random(42)
    samples = [
        sample_clipped_lognormal(median=20.0, sigma=0.38, min_val=5.0, max_val=120.0, rng=rng)
        for _ in range(1500)
    ]
    assert min(samples) >= 5.0
    assert max(samples) <= 120.0
    # Right-skewed distribution has mean > median
    assert statistics.mean(samples) > statistics.median(samples)
    assert 18.0 <= statistics.median(samples) <= 22.0


def test_jd_length_scales_reading_time() -> None:
    cfg = PacingConfig()
    short_skip = compute_reading_median_sec(120, is_deep_read=False, config=cfg)
    long_skip = compute_reading_median_sec(900, is_deep_read=False, config=cfg)
    short_deep = compute_reading_median_sec(120, is_deep_read=True, config=cfg)
    mid_deep = compute_reading_median_sec(900, is_deep_read=True, config=cfg)
    long_deep = compute_reading_median_sec(1400, is_deep_read=True, config=cfg)

    assert short_skip < long_skip
    assert short_deep < mid_deep < long_deep
    assert short_skip < short_deep
    assert long_skip < mid_deep


def test_compliance_hard_ceilings_enforced() -> None:
    with pytest.raises(ValueError, match="HARD_MAX_DAILY_CAP"):
        PacingConfig(max_applies_per_day=HARD_MAX_DAILY_CAP + 1)

    with pytest.raises(ValueError, match="HARD_MAX_HOURLY_CAP"):
        PacingConfig(max_applies_per_hour=HARD_MAX_HOURLY_CAP + 1)

    warmup_cfg = PacingConfig(max_applies_per_hour=12, max_applies_per_day=45, warmup_mode=True)
    assert warmup_cfg.max_applies_per_hour == 6
    assert warmup_cfg.max_applies_per_day == 20


def test_hourly_and_daily_quotas_persist_across_restarts(tmp_path: Path) -> None:
    state_file = tmp_path / "pacing_state.json"
    cfg = PacingConfig(max_applies_per_hour=3, max_applies_per_day=5)
    t0 = 1_765_000_000.0  # fixed epoch timestamp

    engine = PacingEngine(state_file, config=cfg, rng=random.Random(7))
    for i in range(3):
        verdict = engine.check_preflight(now_ts=t0 + i * 60)
        assert verdict.allowed is True
        engine.record_action("APPLY_SUCCESS", now_ts=t0 + i * 60)

    # Re-instantiate from disk to prove power-loss / restart persistence
    reloaded = PacingEngine(state_file, config=cfg, rng=random.Random(7))
    blocked_hr = reloaded.check_preflight(now_ts=t0 + 240)
    assert blocked_hr.allowed is False
    assert blocked_hr.status == "COOLDOWN_HOURLY_QUOTA"
    assert blocked_hr.wait_seconds > 3000

    # Advance > 1 hour on same day: 2 more allowed, then daily cap (5) trips
    t_later = t0 + 3700.0
    assert reloaded.check_preflight(now_ts=t_later).allowed is True
    reloaded.record_action("APPLY_SUCCESS", now_ts=t_later)
    reloaded.record_action("APPLY_SUCCESS", now_ts=t_later + 30)

    blocked_day = reloaded.check_preflight(now_ts=t_later + 60)
    assert blocked_day.allowed is False
    assert blocked_day.status == "STOP_DAILY_QUOTA_REACHED"


def test_security_challenge_circuit_breaker_locks_until_human_reset(tmp_path: Path) -> None:
    state_file = tmp_path / "pacing_state.json"
    t0 = 1_765_000_000.0
    engine = PacingEngine(state_file, rng=random.Random(11))

    assert engine.check_preflight(now_ts=t0).allowed is True
    engine.trip_security_challenge("Slider verification detected", "https://platform.example.com/verify", now_ts=t0)

    # Even after restarting process, breaker remains OPEN
    restarted = PacingEngine(state_file, rng=random.Random(11))
    verdict = restarted.check_preflight(now_ts=t0 + 10)
    assert verdict.allowed is False
    assert verdict.status == "BLOCKED_SECURITY_CHALLENGE"
    assert verdict.circuit_state == "OPEN_SECURITY_CHALLENGE"

    plan = restarted.plan_interaction("Sample JD text", match_score=92.0, now_ts=t0 + 15)
    assert plan.allowed_to_apply is False
    assert plan.decision == "BLOCKED_CIRCUIT_OR_QUOTA"

    # Human resolves slider and runs reset
    restarted.reset_security_challenge("Human solved slider")
    after_reset = restarted.check_preflight(now_ts=t0 + 120)
    assert after_reset.allowed is True
    assert after_reset.circuit_state == "CLOSED"


def test_batch_fatigue_micro_break_triggers_and_resets(tmp_path: Path) -> None:
    state_file = tmp_path / "pacing_state.json"
    cfg = PacingConfig(
        micro_break_views_min=3,
        micro_break_views_max=3,
        micro_break_applies_min=2,
        micro_break_applies_max=2,
    )
    engine = PacingEngine(state_file, config=cfg, rng=random.Random(9))
    t0 = 1_765_000_000.0

    p1 = engine.plan_interaction(500, match_score=85.0, now_ts=t0)
    assert p1.micro_break_after_sec == 0.0
    engine.record_action("APPLY_SUCCESS", now_ts=t0 + 30)

    # Second apply hits applies_target=2 -> schedules Tier-1 compact breather (38-90s)
    p2 = engine.plan_interaction(500, match_score=88.0, now_ts=t0 + 60)
    assert cfg.short_breather_min_sec <= p2.micro_break_after_sec <= cfg.short_breather_max_sec

    engine.record_action("APPLY_SUCCESS", took_micro_break=True, now_ts=t0 + 300)
    p3 = engine.plan_interaction(500, match_score=88.0, now_ts=t0 + 320)
    assert p3.micro_break_after_sec == 0.0

    # When marathon_threshold_applies is reached, Tier-2 full rest (>=110s) triggers
    cfg_marathon = PacingConfig(
        micro_break_applies_min=1,
        micro_break_applies_max=1,
        marathon_threshold_applies=1,
    )
    marathon_engine = PacingEngine(tmp_path / "marathon_state.json", config=cfg_marathon, rng=random.Random(9))
    pm = marathon_engine.plan_interaction(500, match_score=88.0, now_ts=t0)
    assert pm.micro_break_after_sec >= cfg_marathon.micro_break_min_sec


def test_adaptive_three_gear_upshift_burst_downshift_and_post_reset_slow_start(tmp_path: Path) -> None:
    state_file = tmp_path / "pacing_state.json"
    cfg = PacingConfig(
        max_applies_per_15m=5,
        max_applies_per_hour=15,
        max_applies_per_day=30,
        fast_track_streak_threshold=3,
    )
    engine = PacingEngine(state_file, config=cfg, rng=random.Random(21))
    t0 = 1_765_000_000.0

    # Starts in CRUISE gear
    g0, m0 = engine.resolve_adaptive_gear(now_ts=t0)
    assert g0 == "CRUISE"
    assert m0 == 1.0

    # 3 clean actions (1 apply + 2 skips) establish streak=3 while 15m applies=1 <= 3 -> FAST_TRACK!
    engine.record_action("APPLY_SUCCESS", now_ts=t0 + 10)
    engine.record_action("VIEW_SKIP", now_ts=t0 + 25)
    engine.record_action("VIEW_SKIP", now_ts=t0 + 40)

    g_fast, m_fast = engine.resolve_adaptive_gear(now_ts=t0 + 50, direct_url_mode=True)
    assert g_fast == "FAST_TRACK"
    assert m_fast < 0.68  # 0.68 * 0.90 direct_url_bonus_factor

    # Approaching 15m burst limit (4/5 applies in 15m) downshifts automatically to CAUTIOUS
    engine.record_action("APPLY_SUCCESS", now_ts=t0 + 80)
    engine.record_action("APPLY_SUCCESS", now_ts=t0 + 120)
    engine.record_action("APPLY_SUCCESS", now_ts=t0 + 160)
    g_near_burst, _ = engine.resolve_adaptive_gear(now_ts=t0 + 180)
    assert g_near_burst == "CAUTIOUS"

    # Hitting 5/5 in 15m triggers COOLDOWN_BURST_15M
    engine.record_action("APPLY_SUCCESS", now_ts=t0 + 200)
    v_burst = engine.check_preflight(now_ts=t0 + 210)
    assert v_burst.allowed is False
    assert v_burst.status == "COOLDOWN_BURST_15M"
    assert v_burst.wait_seconds > 600

    # After 16 minutes, 15m window clears; tripping & resetting challenge enforces 2-step CAUTIOUS slow-start
    t_clear = t0 + 1100.0
    engine.trip_security_challenge("Test prompt", now_ts=t_clear)
    engine.reset_security_challenge("Cleared manually")

    g_reset1, _ = engine.resolve_adaptive_gear(now_ts=t_clear + 10)
    assert g_reset1 == "CAUTIOUS"
    engine.record_action("VIEW_SKIP", now_ts=t_clear + 20)
    g_reset2, _ = engine.resolve_adaptive_gear(now_ts=t_clear + 25)
    assert g_reset2 == "CAUTIOUS"
    engine.record_action("VIEW_SKIP", now_ts=t_clear + 35)
    g_recovered, _ = engine.resolve_adaptive_gear(now_ts=t_clear + 40)
    assert g_recovered == "CRUISE"


def test_compute_overlap_dwell_credit_reduces_idle_wait(tmp_path: Path) -> None:
    state_file = tmp_path / "pacing_state.json"
    cfg = PacingConfig(min_residual_deep_dwell_sec=6.5)
    engine = PacingEngine(state_file, config=cfg, rng=random.Random(99))
    t0 = 1_765_000_000.0

    plan = engine.plan_interaction(
        jd_text_or_length=900,
        match_score=88.0,
        compute_elapsed_sec=10.0,
        direct_url_mode=True,
        now_ts=t0,
    )
    assert plan.allowed_to_apply is True
    assert plan.residual_dwell_sec >= 6.5
    assert plan.residual_dwell_sec < plan.reading_dwell_sec
    assert plan.compute_credit_sec > 0.0
