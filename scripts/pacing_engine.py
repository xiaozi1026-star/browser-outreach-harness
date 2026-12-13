"""Adaptive human-like log-normal pacing engine and multi-tier circuit-breaker state machine (v1.0.0).

Key Architecture:
1. Three-Gear Adaptive Pacing (AIMD-inspired):
   - `CAUTIOUS` (1.25x dwell): New-account warmup, post-challenge slow-start (first 2 actions
     after `reset-challenge`), or when approaching the 15-minute rolling burst envelope.
   - `CRUISE` (1.00x dwell): Standard calibrated human scan speed for structured JDs.
   - `FAST_TRACK` (0.68x dwell): Automatically unlocked after `>= 3` consecutive clean
     actions when 15-minute rolling density is low (especially in Direct-URL wave mode
     where zero search-list lazy-scroll QPS is generated).
2. Compute-Overlap Dwell Credit (`compute_elapsed_sec`):
   - Credits wall-clock time already spent tailoring, rendering, and auditing the resume
     while the JD tab was open, eliminating 15-25s of redundant serial waiting per job.
3. Rolling 15-Minute Micro-Burst Guard (`max_applies_per_15m`) + Two-Tier Micro-Breaks:
   - Smooths short-term bursts while avoiding multi-minute stalls on compact 5-10 job waves.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import random
import tempfile
import time
from typing import Any, Literal

HARD_MAX_DAILY_CAP = 80
HARD_MAX_HOURLY_CAP = 25

CircuitState = Literal["CLOSED", "OPEN_SECURITY_CHALLENGE"]
ActionType = Literal["VIEW_SKIP", "APPLY_SUCCESS"]
AdaptiveGear = Literal["CAUTIOUS", "CRUISE", "FAST_TRACK"]


@dataclass
class PacingConfig:
    """Configuration for adaptive reading dwell, compute overlap, micro-breaks, and quotas."""

    max_applies_per_15m: int = 6
    max_applies_per_hour: int = 18
    max_applies_per_day: int = 45
    warmup_mode: bool = False
    min_match_score: float = 75.0

    # Adaptive 3-gear multipliers (AIMD-style)
    adaptive_speed: bool = True
    cautious_multiplier: float = 1.25
    cruise_multiplier: float = 1.00
    fast_track_multiplier: float = 0.68
    fast_track_streak_threshold: int = 3
    direct_url_bonus_factor: float = 0.90

    # Log-normal shape parameter (right-skewed heavy tail typical of human web dwell)
    sigma_dwell: float = 0.36

    # Quick-skim parameters for low-match / rejected JDs
    skip_base_sec: float = 2.2
    skip_chars_per_sec: float = 75.0
    skip_min_sec: float = 2.0
    skip_max_sec: float = 18.0
    min_residual_skip_dwell_sec: float = 1.8

    # Calibrated deep-scan parameters for matched structured JDs
    deep_base_sec: float = 7.5
    deep_chars_per_sec: float = 42.0
    deep_min_sec: float = 9.0
    deep_max_sec: float = 68.0
    min_residual_deep_dwell_sec: float = 6.5

    # Chat greeting composition & review pause
    compose_median_sec: float = 4.2
    compose_sigma: float = 0.30
    compose_min_sec: float = 2.5
    compose_max_sec: float = 12.0

    # High-DPI resume image selection & preview pause
    image_upload_median_sec: float = 3.2
    image_upload_sigma: float = 0.28
    image_upload_min_sec: float = 2.0
    image_upload_max_sec: float = 10.0

    # Two-tier physiological batch fatigue micro-breaks:
    # Tier 1 (compact breather 45-85s after 6-8 applies); Tier 2 (full rest 140-260s on marathon >=12 applies)
    micro_break_views_min: int = 10
    micro_break_views_max: int = 14
    micro_break_applies_min: int = 6
    micro_break_applies_max: int = 8
    short_breather_median_sec: float = 58.0
    short_breather_min_sec: float = 38.0
    short_breather_max_sec: float = 90.0
    marathon_threshold_applies: int = 12
    micro_break_median_sec: float = 180.0
    micro_break_sigma: float = 0.32
    micro_break_min_sec: float = 110.0
    micro_break_max_sec: float = 320.0

    # Optional active human waking window (local hours, e.g., 8..23 -> 08:00 to 23:59)
    enforce_active_hours: bool = False
    active_hour_start: int = 8
    active_hour_end: int = 23

    def __post_init__(self) -> None:
        if self.warmup_mode:
            self.max_applies_per_15m = min(self.max_applies_per_15m, 3)
            self.max_applies_per_hour = min(self.max_applies_per_hour, 6)
            self.max_applies_per_day = min(self.max_applies_per_day, 20)
        if self.max_applies_per_day > HARD_MAX_DAILY_CAP:
            raise ValueError(
                f"max_applies_per_day={self.max_applies_per_day} exceeds safe compliance "
                f"ceiling HARD_MAX_DAILY_CAP={HARD_MAX_DAILY_CAP}."
            )
        if self.max_applies_per_hour > HARD_MAX_HOURLY_CAP:
            raise ValueError(
                f"max_applies_per_hour={self.max_applies_per_hour} exceeds safe compliance "
                f"ceiling HARD_MAX_HOURLY_CAP={HARD_MAX_HOURLY_CAP}."
            )
        if self.max_applies_per_day < 1 or self.max_applies_per_hour < 1 or self.max_applies_per_15m < 1:
            raise ValueError("Quota limits must be positive integers.")


@dataclass
class PreflightVerdict:
    """Result of checking circuit breaker and 15m/hourly/daily quotas before acting."""

    allowed: bool
    status: Literal[
        "OK",
        "BLOCKED_SECURITY_CHALLENGE",
        "STOP_DAILY_QUOTA_REACHED",
        "COOLDOWN_HOURLY_QUOTA",
        "COOLDOWN_BURST_15M",
        "OUTSIDE_ACTIVE_HOURS",
    ]
    wait_seconds: float
    burst_15m_used: int
    burst_15m_limit: int
    hourly_used: int
    hourly_limit: int
    daily_used: int
    daily_limit: int
    adaptive_gear: AdaptiveGear
    clean_streak: int
    circuit_state: CircuitState
    message: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class PacingPlan:
    """Concrete randomized & compute-overlapped human timing plan for one JD."""

    allowed_to_apply: bool
    decision: Literal["APPLY", "SKIP_LOW_MATCH", "BLOCKED_CIRCUIT_OR_QUOTA"]
    preflight_status: str
    adaptive_gear: AdaptiveGear
    gear_multiplier: float
    jd_char_count: int
    match_score: float
    reading_dwell_sec: float
    compute_credit_sec: float
    residual_dwell_sec: float
    greeting_compose_sec: float
    image_attach_sec: float
    micro_break_after_sec: float
    total_estimated_sec: float
    scroll_fractions: list[float] = field(default_factory=list)
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def sample_clipped_lognormal(
    median: float,
    sigma: float,
    min_val: float,
    max_val: float,
    rng: random.Random | None = None,
) -> float:
    """Sample X ~ LogNormal(ln(median), sigma^2) clipped to [min_val, max_val]."""
    if median <= 0:
        raise ValueError(f"median must be > 0, got {median}")
    if sigma < 0:
        raise ValueError(f"sigma must be >= 0, got {sigma}")
    if min_val > max_val:
        raise ValueError(f"min_val ({min_val}) cannot exceed max_val ({max_val})")
    generator = rng or random
    raw = math.exp(generator.gauss(math.log(median), sigma))
    return round(max(min_val, min(max_val, raw)), 2)


def compute_reading_median_sec(
    jd_char_count: int,
    is_deep_read: bool,
    config: PacingConfig,
) -> float:
    """Compute baseline median reading dwell time scaled by JD character count."""
    effective_len = max(0, jd_char_count)
    if is_deep_read:
        capped = min(effective_len, 2200)
        return config.deep_base_sec + (capped / config.deep_chars_per_sec)
    capped = min(effective_len, 1200)
    return config.skip_base_sec + (capped / config.skip_chars_per_sec)


class PacingEngine:
    """Persistent state machine managing adaptive speed gears, quotas, and circuit breaking."""

    def __init__(
        self,
        state_path: str | Path,
        config: PacingConfig | None = None,
        rng: random.Random | None = None,
    ) -> None:
        self.state_path = Path(state_path)
        self.config = config or PacingConfig()
        self.rng = rng or random.Random()
        self.state = self._load_or_init_state()

    def _default_state(self) -> dict[str, Any]:
        return {
            "schema_version": 2,
            "circuit_state": "CLOSED",
            "challenge_reason": "",
            "challenge_page_url": "",
            "challenge_tripped_at": "",
            "clean_streak": 0,
            "post_reset_cautious_remaining": 0,
            "apply_timestamps": [],
            "view_timestamps": [],
            "views_since_last_break": 0,
            "applies_since_last_break": 0,
            "next_break_views_target": self.rng.randint(
                self.config.micro_break_views_min,
                self.config.micro_break_views_max,
            ),
            "next_break_applies_target": self.rng.randint(
                self.config.micro_break_applies_min,
                self.config.micro_break_applies_max,
            ),
            "last_updated_at": "",
        }

    def _load_or_init_state(self) -> dict[str, Any]:
        if not self.state_path.exists():
            state = self._default_state()
            self._save_state(state)
            return state
        raw = json.loads(self.state_path.read_text(encoding="utf-8"))
        base = self._default_state()
        base.update(raw)
        return base

    def _save_state(self, state: dict[str, Any] | None = None) -> None:
        target_state = state if state is not None else self.state
        target_state["last_updated_at"] = datetime.now(timezone.utc).isoformat()
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            dir=str(self.state_path.parent),
            prefix=".pacing_state_",
            suffix=".tmp",
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(target_state, handle, ensure_ascii=False, indent=2)
            os.replace(tmp_name, self.state_path)
        except Exception:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
            raise

    def _prune_old_timestamps(self, now_ts: float) -> None:
        cutoff = now_ts - 7 * 86400.0
        self.state["apply_timestamps"] = [
            float(ts) for ts in self.state.get("apply_timestamps", []) if float(ts) >= cutoff
        ]
        self.state["view_timestamps"] = [
            float(ts) for ts in self.state.get("view_timestamps", []) if float(ts) >= cutoff
        ]

    @staticmethod
    def _is_same_local_day(ts_a: float, ts_b: float) -> bool:
        dt_a = datetime.fromtimestamp(ts_a).astimezone()
        dt_b = datetime.fromtimestamp(ts_b).astimezone()
        return (dt_a.year, dt_a.month, dt_a.day) == (dt_b.year, dt_b.month, dt_b.day)

    def _counts(self, now_ts: float) -> tuple[list[float], list[float], int]:
        self._prune_old_timestamps(now_ts)
        applies = sorted(float(ts) for ts in self.state["apply_timestamps"] if float(ts) <= now_ts + 1.0)
        rolling_15m = [ts for ts in applies if ts > now_ts - 900.0]
        rolling_hour = [ts for ts in applies if ts > now_ts - 3600.0]
        daily_count = sum(1 for ts in applies if self._is_same_local_day(ts, now_ts))
        return rolling_15m, rolling_hour, daily_count

    def resolve_adaptive_gear(
        self,
        now_ts: float | None = None,
        direct_url_mode: bool = False,
    ) -> tuple[AdaptiveGear, float]:
        """Select speed gear dynamically based on clean streak, warmup, and 15m density."""
        now = float(now_ts if now_ts is not None else time.time())
        rolling_15m, _, _ = self._counts(now)
        burst_used = len(rolling_15m)
        clean_streak = int(self.state.get("clean_streak", 0))
        cautious_rem = int(self.state.get("post_reset_cautious_remaining", 0))

        if not self.config.adaptive_speed:
            return "CRUISE", self.config.cruise_multiplier

        # Downshift to CAUTIOUS on warmup, post-challenge slow start, or near 15m burst ceiling
        if (
            self.config.warmup_mode
            or cautious_rem > 0
            or (self.config.max_applies_per_15m >= 3 and burst_used >= self.config.max_applies_per_15m - 1)
        ):
            return "CAUTIOUS", self.config.cautious_multiplier

        # Upshift to FAST_TRACK once clean streak is established and 15m density is comfortable
        if clean_streak >= self.config.fast_track_streak_threshold and burst_used <= max(
            1, self.config.max_applies_per_15m - 2
        ):
            mult = self.config.fast_track_multiplier
            if direct_url_mode:
                mult = round(mult * self.config.direct_url_bonus_factor, 3)
            return "FAST_TRACK", mult

        mult = self.config.cruise_multiplier
        if direct_url_mode:
            mult = round(mult * self.config.direct_url_bonus_factor, 3)
        return "CRUISE", mult

    def check_preflight(self, now_ts: float | None = None) -> PreflightVerdict:
        """Evaluate circuit breaker, active window, daily cap, hourly cap, and 15m burst cap."""
        now = float(now_ts if now_ts is not None else time.time())
        rolling_15m, rolling_hour, daily_used = self._counts(now)
        burst_15m_used = len(rolling_15m)
        hourly_used = len(rolling_hour)
        clean_streak = int(self.state.get("clean_streak", 0))
        gear, _ = self.resolve_adaptive_gear(now_ts=now)
        circuit_state: CircuitState = self.state.get("circuit_state", "CLOSED")

        if circuit_state != "CLOSED":
            reason = self.state.get("challenge_reason") or "Platform verification / anomaly detected"
            return PreflightVerdict(
                allowed=False,
                status="BLOCKED_SECURITY_CHALLENGE",
                wait_seconds=0.0,
                burst_15m_used=burst_15m_used,
                burst_15m_limit=self.config.max_applies_per_15m,
                hourly_used=hourly_used,
                hourly_limit=self.config.max_applies_per_hour,
                daily_used=daily_used,
                daily_limit=self.config.max_applies_per_day,
                adaptive_gear="CAUTIOUS",
                clean_streak=clean_streak,
                circuit_state=circuit_state,
                message=(
                    f"CIRCUIT BREAKER OPEN: {reason}. Automation halted immediately for account safety. "
                    "Please complete verification manually in the browser and run `reset-challenge`."
                ),
            )

        if self.config.enforce_active_hours:
            local_hour = datetime.fromtimestamp(now).astimezone().hour
            in_window = self.config.active_hour_start <= local_hour <= self.config.active_hour_end
            if not in_window:
                return PreflightVerdict(
                    allowed=False,
                    status="OUTSIDE_ACTIVE_HOURS",
                    wait_seconds=0.0,
                    burst_15m_used=burst_15m_used,
                    burst_15m_limit=self.config.max_applies_per_15m,
                    hourly_used=hourly_used,
                    hourly_limit=self.config.max_applies_per_hour,
                    daily_used=daily_used,
                    daily_limit=self.config.max_applies_per_day,
                    adaptive_gear=gear,
                    clean_streak=clean_streak,
                    circuit_state=circuit_state,
                    message=(
                        f"Current local hour ({local_hour:02d}:00) is outside configured active window "
                        f"({self.config.active_hour_start:02d}:00-{self.config.active_hour_end:02d}:59)."
                    ),
                )

        if daily_used >= self.config.max_applies_per_day:
            return PreflightVerdict(
                allowed=False,
                status="STOP_DAILY_QUOTA_REACHED",
                wait_seconds=0.0,
                burst_15m_used=burst_15m_used,
                burst_15m_limit=self.config.max_applies_per_15m,
                hourly_used=hourly_used,
                hourly_limit=self.config.max_applies_per_hour,
                daily_used=daily_used,
                daily_limit=self.config.max_applies_per_day,
                adaptive_gear=gear,
                clean_streak=clean_streak,
                circuit_state=circuit_state,
                message=(
                    f"Daily safe greeting quota reached ({daily_used}/{self.config.max_applies_per_day}). "
                    "Stop applying for today to maintain high account reputation."
                ),
            )

        if hourly_used >= self.config.max_applies_per_hour:
            oldest_in_hour = rolling_hour[0]
            wait_sec = round(max(5.0, (oldest_in_hour + 3600.0) - now + self.rng.uniform(8.0, 30.0)), 2)
            return PreflightVerdict(
                allowed=False,
                status="COOLDOWN_HOURLY_QUOTA",
                wait_seconds=wait_sec,
                burst_15m_used=burst_15m_used,
                burst_15m_limit=self.config.max_applies_per_15m,
                hourly_used=hourly_used,
                hourly_limit=self.config.max_applies_per_hour,
                daily_used=daily_used,
                daily_limit=self.config.max_applies_per_day,
                adaptive_gear="CAUTIOUS",
                clean_streak=clean_streak,
                circuit_state=circuit_state,
                message=(
                    f"Rolling 60-min greeting quota reached ({hourly_used}/{self.config.max_applies_per_hour}). "
                    f"Cool down for {wait_sec:.0f}s before initiating another chat."
                ),
            )

        if burst_15m_used >= self.config.max_applies_per_15m:
            oldest_in_15m = rolling_15m[0]
            wait_sec = round(max(5.0, (oldest_in_15m + 900.0) - now + self.rng.uniform(6.0, 22.0)), 2)
            return PreflightVerdict(
                allowed=False,
                status="COOLDOWN_BURST_15M",
                wait_seconds=wait_sec,
                burst_15m_used=burst_15m_used,
                burst_15m_limit=self.config.max_applies_per_15m,
                hourly_used=hourly_used,
                hourly_limit=self.config.max_applies_per_hour,
                daily_used=daily_used,
                daily_limit=self.config.max_applies_per_day,
                adaptive_gear="CAUTIOUS",
                clean_streak=clean_streak,
                circuit_state=circuit_state,
                message=(
                    f"Rolling 15-min burst limit reached ({burst_15m_used}/{self.config.max_applies_per_15m}). "
                    f"Smooth pacing pause for {wait_sec:.0f}s."
                ),
            )

        return PreflightVerdict(
            allowed=True,
            status="OK",
            wait_seconds=0.0,
            burst_15m_used=burst_15m_used,
            burst_15m_limit=self.config.max_applies_per_15m,
            hourly_used=hourly_used,
            hourly_limit=self.config.max_applies_per_hour,
            daily_used=daily_used,
            daily_limit=self.config.max_applies_per_day,
            adaptive_gear=gear,
            clean_streak=clean_streak,
            circuit_state=circuit_state,
            message=f"Preflight passed (gear={gear}, streak={clean_streak}). Safe to proceed.",
        )

    def _generate_scroll_fractions(self, is_deep_read: bool, gear: AdaptiveGear) -> list[float]:
        if not is_deep_read:
            return [round(self.rng.uniform(0.35, 0.65), 2)]
        steps = self.rng.randint(2, 3) if gear == "FAST_TRACK" else self.rng.randint(3, 4)
        raw_points = sorted(self.rng.uniform(0.22, 0.90) for _ in range(steps - 1))
        return [round(p, 2) for p in raw_points] + [1.0]

    def plan_interaction(
        self,
        jd_text_or_length: str | int,
        match_score: float,
        will_send_image: bool = True,
        compute_elapsed_sec: float = 0.0,
        direct_url_mode: bool = False,
        now_ts: float | None = None,
    ) -> PacingPlan:
        """Compute adaptive log-normal dwell, deducting compute_elapsed_sec overlap credit."""
        now = float(now_ts if now_ts is not None else time.time())
        verdict = self.check_preflight(now_ts=now)
        jd_len = (
            len(jd_text_or_length.strip())
            if isinstance(jd_text_or_length, str)
            else max(0, int(jd_text_or_length))
        )

        if not verdict.allowed:
            return PacingPlan(
                allowed_to_apply=False,
                decision="BLOCKED_CIRCUIT_OR_QUOTA",
                preflight_status=verdict.status,
                adaptive_gear=verdict.adaptive_gear,
                gear_multiplier=self.config.cautious_multiplier,
                jd_char_count=jd_len,
                match_score=match_score,
                reading_dwell_sec=0.0,
                compute_credit_sec=0.0,
                residual_dwell_sec=0.0,
                greeting_compose_sec=0.0,
                image_attach_sec=0.0,
                micro_break_after_sec=verdict.wait_seconds,
                total_estimated_sec=verdict.wait_seconds,
                scroll_fractions=[],
                reason=verdict.message,
            )

        gear, mult = self.resolve_adaptive_gear(now_ts=now, direct_url_mode=direct_url_mode)
        is_high_match = match_score >= self.config.min_match_score
        base_median = compute_reading_median_sec(jd_len, is_deep_read=is_high_match, config=self.config)
        scaled_median = max(1.5, base_median * mult)
        credit_in = max(0.0, float(compute_elapsed_sec))

        if is_high_match:
            min_floor = round(self.config.deep_min_sec * min(1.0, mult + 0.12), 2)
            dwell_sec = sample_clipped_lognormal(
                median=scaled_median,
                sigma=self.config.sigma_dwell,
                min_val=min_floor,
                max_val=self.config.deep_max_sec,
                rng=self.rng,
            )
            residual_dwell = round(
                max(self.config.min_residual_deep_dwell_sec, dwell_sec - credit_in),
                2,
            )
            actual_credit = round(max(0.0, dwell_sec - residual_dwell), 2)

            compose_sec = sample_clipped_lognormal(
                median=max(2.2, self.config.compose_median_sec * min(1.15, mult + 0.1)),
                sigma=self.config.compose_sigma,
                min_val=self.config.compose_min_sec,
                max_val=self.config.compose_max_sec,
                rng=self.rng,
            )
            image_sec = (
                sample_clipped_lognormal(
                    median=max(1.8, self.config.image_upload_median_sec * min(1.15, mult + 0.1)),
                    sigma=self.config.image_upload_sigma,
                    min_val=self.config.image_upload_min_sec,
                    max_val=self.config.image_upload_max_sec,
                    rng=self.rng,
                )
                if will_send_image
                else 0.0
            )
            decision: Literal["APPLY", "SKIP_LOW_MATCH"] = "APPLY"
            projected_applies = int(self.state.get("applies_since_last_break", 0)) + 1
            reason = (
                f"Match score {match_score:.1f} >= {self.config.min_match_score:.1f} "
                f"(gear={gear}, x{mult:.2f}, credit={actual_credit:.1f}s): ready for outreach."
            )
        else:
            dwell_sec = sample_clipped_lognormal(
                median=scaled_median,
                sigma=self.config.sigma_dwell,
                min_val=self.config.skip_min_sec,
                max_val=self.config.skip_max_sec,
                rng=self.rng,
            )
            residual_dwell = round(
                max(self.config.min_residual_skip_dwell_sec, dwell_sec - credit_in),
                2,
            )
            actual_credit = round(max(0.0, dwell_sec - residual_dwell), 2)
            compose_sec = 0.0
            image_sec = 0.0
            decision = "SKIP_LOW_MATCH"
            projected_applies = int(self.state.get("applies_since_last_break", 0))
            reason = (
                f"Match score {match_score:.1f} < {self.config.min_match_score:.1f} "
                f"(gear={gear}): quick skim and skip to protect reply-rate weight."
            )

        projected_views = int(self.state.get("views_since_last_break", 0)) + 1
        need_break = (
            projected_views >= int(self.state.get("next_break_views_target", 12))
            or projected_applies >= int(self.state.get("next_break_applies_target", 6))
        )

        if not need_break:
            micro_break_sec = 0.0
        elif verdict.daily_used + 1 >= self.config.marathon_threshold_applies:
            # Tier 2 marathon break
            micro_break_sec = sample_clipped_lognormal(
                median=self.config.micro_break_median_sec,
                sigma=self.config.micro_break_sigma,
                min_val=self.config.micro_break_min_sec,
                max_val=self.config.micro_break_max_sec,
                rng=self.rng,
            )
        else:
            # Tier 1 compact breather so 6-10 job batches stay brisk
            micro_break_sec = sample_clipped_lognormal(
                median=self.config.short_breather_median_sec,
                sigma=0.28,
                min_val=self.config.short_breather_min_sec,
                max_val=self.config.short_breather_max_sec,
                rng=self.rng,
            )

        total_sec = round(residual_dwell + compose_sec + image_sec + micro_break_sec, 2)
        return PacingPlan(
            allowed_to_apply=is_high_match,
            decision=decision,
            preflight_status=verdict.status,
            adaptive_gear=gear,
            gear_multiplier=mult,
            jd_char_count=jd_len,
            match_score=match_score,
            reading_dwell_sec=dwell_sec,
            compute_credit_sec=actual_credit,
            residual_dwell_sec=residual_dwell,
            greeting_compose_sec=compose_sec,
            image_attach_sec=image_sec,
            micro_break_after_sec=micro_break_sec,
            total_estimated_sec=total_sec,
            scroll_fractions=self._generate_scroll_fractions(is_deep_read=is_high_match, gear=gear),
            reason=reason,
        )

    def record_action(
        self,
        action_type: ActionType,
        took_micro_break: bool = False,
        now_ts: float | None = None,
    ) -> dict[str, Any]:
        """Persist a completed JD skim or greeting action and advance clean streak / gears."""
        now = float(now_ts if now_ts is not None else time.time())
        self._prune_old_timestamps(now)
        self.state["view_timestamps"].append(now)
        self.state["views_since_last_break"] = int(self.state.get("views_since_last_break", 0)) + 1
        self.state["clean_streak"] = int(self.state.get("clean_streak", 0)) + 1

        cautious_rem = int(self.state.get("post_reset_cautious_remaining", 0))
        if cautious_rem > 0:
            self.state["post_reset_cautious_remaining"] = cautious_rem - 1

        if action_type == "APPLY_SUCCESS":
            self.state["apply_timestamps"].append(now)
            self.state["applies_since_last_break"] = int(self.state.get("applies_since_last_break", 0)) + 1

        if took_micro_break:
            self.state["views_since_last_break"] = 0
            self.state["applies_since_last_break"] = 0
            self.state["next_break_views_target"] = self.rng.randint(
                self.config.micro_break_views_min,
                self.config.micro_break_views_max,
            )
            self.state["next_break_applies_target"] = self.rng.randint(
                self.config.micro_break_applies_min,
                self.config.micro_break_applies_max,
            )

        self._save_state()
        verdict = self.check_preflight(now_ts=now)
        return {
            "recorded_action": action_type,
            "took_micro_break": took_micro_break,
            "clean_streak": self.state["clean_streak"],
            "views_since_last_break": self.state["views_since_last_break"],
            "applies_since_last_break": self.state["applies_since_last_break"],
            "preflight_after": verdict.to_dict(),
        }

    def trip_security_challenge(
        self,
        reason: str,
        page_url: str = "",
        now_ts: float | None = None,
    ) -> dict[str, Any]:
        """Immediately open circuit breaker and reset clean_streak to 0."""
        now = float(now_ts if now_ts is not None else time.time())
        iso_now = datetime.fromtimestamp(now, tz=timezone.utc).isoformat()
        self.state["circuit_state"] = "OPEN_SECURITY_CHALLENGE"
        self.state["challenge_reason"] = reason.strip() or "Security verification detected"
        self.state["challenge_page_url"] = page_url.strip()
        self.state["challenge_tripped_at"] = iso_now
        self.state["clean_streak"] = 0
        self._save_state()
        return {
            "circuit_state": self.state["circuit_state"],
            "challenge_reason": self.state["challenge_reason"],
            "challenge_page_url": self.state["challenge_page_url"],
            "challenge_tripped_at": iso_now,
        }

    def reset_security_challenge(self, operator_note: str = "Human resolved verification") -> dict[str, Any]:
        """Close breaker and enforce 2 cautious slow-start actions before upshifting."""
        self.state["circuit_state"] = "CLOSED"
        self.state["challenge_reason"] = ""
        self.state["challenge_page_url"] = ""
        self.state["challenge_tripped_at"] = ""
        self.state["clean_streak"] = 0
        self.state["post_reset_cautious_remaining"] = 2
        self.state["last_human_reset_note"] = operator_note
        self._save_state()
        return {
            "circuit_state": "CLOSED",
            "adaptive_gear": "CAUTIOUS",
            "post_reset_cautious_remaining": 2,
            "operator_note": operator_note,
        }
