"""Deterministic target pre-screening, bilingual synonym expansion, and match scoring (v1.0.0).

Key Features:
1. Built-in bilingual AI/Product/Data synonym expansion (`SYNONYM_CLUSTERS`) so requirements written
   in Chinese ("多智能体", "需求洞察", "效果验证", "检索增强") match English config tokens
   ("Agent", "User Research", "Eval", "RAG") and vice versa without manual hacks.
2. Separate `min_daily_salary_rmb` (for `元/天` internships) vs `min_monthly_salary_k`
   (for `K` full-time roles), plus Private-Use-Area (`\\ue000-\\uf8ff`) glyph stripping so
   custom web-font obfuscation never causes false rejections.
3. Optional `reject_pure_annotation` filter to skip pure data-labeling posts cleanly.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import re
from typing import Any

DEFAULT_OUTSOURCING_PATTERNS = (
    "外包",
    "人力外派",
    "驻场",
    "劳务派遣",
    "劳务外包",
    "外协",
    "od模式",
    "huawei od",
    "华为od",
    "中软国际",
    "软通动力",
    "博彦科技",
    "文思海辉",
    "法本信息",
    "润和软件",
    "诚迈科技",
    "微创软件",
    "科锐国际外派",
)

DEFAULT_PURE_ANNOTATION_TITLE_PATTERNS = (
    "数据标注",
    "标注实习",
    "标注/质检",
    "审核标注",
    "语音转写标注",
)

# Bilingual bidirectional synonym clusters learned from real domestic AI JDs
SYNONYM_CLUSTERS: tuple[tuple[str, ...], ...] = (
    ("agent", "multi-agent", "智能体", "多智能体", "ai native", "langgraph", "mcp", "工具调用"),
    ("评测", "评估", "eval", "evaluation", "gsb", "测试集", "测试用例", "badcase", "效果验证", "模型竞技场"),
    ("rag", "检索增强", "知识库", "向量检索"),
    ("大模型", "llm", "aigc", "生成式ai", "多模态"),
    ("工作流", "workflow", "skill", "dify", "coze", "自动化流程", "vibe coding", "ai coding"),
    ("数据分析", "数据洞察", "指标体系", "数据验证", "a/b测试", "ab测试", "因果推断", "漏斗"),
    ("用户研究", "用研", "用户访谈", "用户洞察", "需求洞察", "需求分析", "场景拆解"),
    ("产品", "pm", "产品经理", "prd", "原型设计", "产品规划"),
    ("prompt", "提示词", "上下文工程"),
)

_PUA_RE = re.compile(r"[\ue000-\uf8ff]")


def _build_synonym_lookup() -> dict[str, tuple[str, ...]]:
    lookup: dict[str, set[str]] = {}
    for cluster in SYNONYM_CLUSTERS:
        norm_cluster = {c.strip().lower() for c in cluster if c.strip()}
        for item in norm_cluster:
            lookup.setdefault(item, set()).update(norm_cluster)
    return {k: tuple(sorted(v)) for k, v in lookup.items()}


SYNONYM_LOOKUP = _build_synonym_lookup()


@dataclass
class CandidatePreferences:
    """Candidate hard filters and matching preferences."""

    target_cities: list[str] = field(default_factory=list)
    min_monthly_salary_k: int = 0
    min_daily_salary_rmb: int = 0
    reject_outsourcing: bool = True
    reject_pure_annotation: bool = False
    enable_synonyms: bool = True
    blacklisted_companies: list[str] = field(default_factory=list)
    blacklisted_keywords: list[str] = field(default_factory=list)
    must_have_any_keywords: list[str] = field(default_factory=list)
    core_skills: list[str] = field(default_factory=list)
    bonus_skills: list[str] = field(default_factory=list)
    target_role_keywords: list[str] = field(default_factory=list)
    min_match_score: float = 75.0


@dataclass
class JobPosting:
    """Normalized job description payload extracted from browser."""

    job_id: str
    company: str
    job_title: str
    city: str = ""
    salary_text: str = ""
    jd_text: str = ""
    hr_active_hint: str = ""


@dataclass
class ScoreResult:
    """Structured JD evaluation result."""

    job_id: str
    company: str
    job_title: str
    match_score: float
    passed_threshold: bool
    hard_rejected: bool
    reject_reasons: list[str] = field(default_factory=list)
    matched_core_skills: list[str] = field(default_factory=list)
    matched_bonus_skills: list[str] = field(default_factory=list)
    missing_core_skills: list[str] = field(default_factory=list)
    score_breakdown: dict[str, float] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def parse_salary_info(salary_text: str) -> tuple[str, float, float] | None:
    """Parse chat-first outreach platform salary string into ('monthly_k' | 'daily_rmb', low, high).

    Returns None when digits are obfuscated by chat-first outreach platform PUA custom font glyphs
    so obfuscated DOM strings never trigger false-negative rejections.
    """
    if not salary_text or _PUA_RE.search(salary_text):
        return None
    k_match = re.search(r"(\d+(?:\.\d+)?)\s*[-~至]\s*(\d+(?:\.\d+)?)\s*[kK千]", salary_text)
    if k_match:
        return "monthly_k", float(k_match.group(1)), float(k_match.group(2))
    day_match = re.search(r"(\d+(?:\.\d+)?)\s*[-~至]\s*(\d+(?:\.\d+)?)\s*元\s*/\s*天", salary_text)
    if day_match:
        return "daily_rmb", float(day_match.group(1)), float(day_match.group(2))
    return None


def parse_salary_range_k(salary_text: str) -> tuple[float, float] | None:
    """Backward-compatible helper returning monthly K range."""
    parsed = parse_salary_info(salary_text)
    if parsed is None:
        return None
    unit, low, high = parsed
    if unit == "daily_rmb":
        return round(low * 21.75 / 1000.0, 2), round(high * 21.75 / 1000.0, 2)
    return low, high


def _raw_token_in_text(token: str, text_lower: str) -> bool:
    t = token.strip().lower()
    if not t:
        return False
    if all(ord(c) < 128 for c in t) and len(t) <= 4:
        return bool(re.search(rf"(?<![a-z0-9_]){re.escape(t)}(?![a-z0-9_])", text_lower))
    return t in text_lower


def _skill_matches_text(skill: str, text_lower: str, enable_synonyms: bool = True) -> bool:
    s = skill.strip().lower()
    if not s:
        return False
    if _raw_token_in_text(s, text_lower):
        return True
    if enable_synonyms and s in SYNONYM_LOOKUP:
        return any(_raw_token_in_text(alias, text_lower) for alias in SYNONYM_LOOKUP[s])
    return False


def score_job_posting(
    job: JobPosting,
    prefs: CandidatePreferences,
    semantic_bonus: float = 0.0,
) -> ScoreResult:
    """Evaluate a job posting against hard filters and synonym-aware skill alignment."""
    combined_text = f"{job.company}\n{job.job_title}\n{job.jd_text}".lower()
    title_lower = job.job_title.lower()
    company_lower = job.company.lower()
    reject_reasons: list[str] = []

    # 1. Company blacklist check
    for blocked_co in prefs.blacklisted_companies:
        if blocked_co.strip() and blocked_co.strip().lower() in company_lower:
            reject_reasons.append(f"Blacklisted company matched: {blocked_co}")

    # 2. Outsourcing / labor-dispatch check
    if prefs.reject_outsourcing:
        for pat in DEFAULT_OUTSOURCING_PATTERNS:
            if pat in combined_text:
                reject_reasons.append(f"Outsourcing / dispatch signal detected: '{pat}'")
                break

    # 3. Optional pure data-annotation title filter
    if prefs.reject_pure_annotation:
        for pat in DEFAULT_PURE_ANNOTATION_TITLE_PATTERNS:
            if pat in title_lower:
                reject_reasons.append(f"Pure data-annotation title rejected: '{pat}'")
                break

    # 4. Custom blacklisted keywords (strict literal match, no synonym expansion)
    for kw in prefs.blacklisted_keywords:
        if kw.strip() and _raw_token_in_text(kw, combined_text):
            reject_reasons.append(f"Blacklisted keyword matched: '{kw}'")

    # 5. City filter
    if prefs.target_cities and job.city.strip():
        city_clean = job.city.strip().lower()
        if not any(
            c.strip().lower() in city_clean or city_clean in c.strip().lower()
            for c in prefs.target_cities
        ):
            reject_reasons.append(f"City '{job.city}' not in target_cities={prefs.target_cities}")

    # 6. Unit-aware salary floor check (distinguishes 元/天 internships from monthly K roles)
    if job.salary_text:
        parsed_sal = parse_salary_info(job.salary_text)
        if parsed_sal is not None:
            unit, _, max_val = parsed_sal
            if unit == "monthly_k" and prefs.min_monthly_salary_k > 0 and max_val < prefs.min_monthly_salary_k:
                reject_reasons.append(
                    f"Salary ceiling {max_val}K < min_monthly_salary_k={prefs.min_monthly_salary_k}K"
                )
            elif unit == "daily_rmb" and prefs.min_daily_salary_rmb > 0 and max_val < prefs.min_daily_salary_rmb:
                reject_reasons.append(
                    f"Daily wage ceiling {max_val}元/天 < min_daily_salary_rmb={prefs.min_daily_salary_rmb}元/天"
                )

    # 7. Must-have domain anchor (synonym-aware)
    if prefs.must_have_any_keywords:
        if not any(
            _skill_matches_text(kw, combined_text, enable_synonyms=prefs.enable_synonyms)
            for kw in prefs.must_have_any_keywords
        ):
            reject_reasons.append(
                f"None of must_have_any_keywords matched: {prefs.must_have_any_keywords}"
            )

    matched_core = [
        s for s in prefs.core_skills if _skill_matches_text(s, combined_text, prefs.enable_synonyms)
    ]
    missing_core = [s for s in prefs.core_skills if s not in matched_core]
    matched_bonus = [
        s for s in prefs.bonus_skills if _skill_matches_text(s, combined_text, prefs.enable_synonyms)
    ]

    if reject_reasons:
        return ScoreResult(
            job_id=job.job_id,
            company=job.company,
            job_title=job.job_title,
            match_score=0.0,
            passed_threshold=False,
            hard_rejected=True,
            reject_reasons=reject_reasons,
            matched_core_skills=matched_core,
            matched_bonus_skills=matched_bonus,
            missing_core_skills=missing_core,
            score_breakdown={"hard_filter": 0.0},
        )

    # Role title alignment (0..30)
    if prefs.target_role_keywords:
        title_hits = sum(
            1
            for rk in prefs.target_role_keywords
            if _skill_matches_text(rk, title_lower, prefs.enable_synonyms)
        )
        role_score = min(
            30.0,
            round(30.0 * (title_hits / max(1, min(2, len(prefs.target_role_keywords)))), 2),
        )
    else:
        role_score = 20.0

    # Core skills coverage (0..45)
    if prefs.core_skills:
        core_ratio = len(matched_core) / len(prefs.core_skills)
        core_score = round(45.0 * core_ratio, 2)
    else:
        core_score = 30.0

    # Bonus skills coverage (0..15)
    if prefs.bonus_skills:
        bonus_ratio = min(1.0, len(matched_bonus) / max(1, min(4, len(prefs.bonus_skills))))
        bonus_score = round(15.0 * bonus_ratio, 2)
    else:
        bonus_score = 10.0

    # HR activity signal (0..10)
    active_hint = (job.hr_active_hint or "").lower()
    if any(k in active_hint for k in ("刚刚活跃", "今日活跃", "在线", "active")):
        hr_score = 10.0
    elif any(k in active_hint for k in ("3日", "本周", "7日")):
        hr_score = 7.0
    elif any(k in active_hint for k in ("2周", "本月")):
        hr_score = 5.0
    elif any(k in active_hint for k in ("半年前", "数月")):
        hr_score = 1.0
    else:
        hr_score = 5.0

    clamped_semantic = max(-15.0, min(15.0, float(semantic_bonus)))
    total = round(
        max(0.0, min(100.0, role_score + core_score + bonus_score + hr_score + clamped_semantic)),
        2,
    )

    return ScoreResult(
        job_id=job.job_id,
        company=job.company,
        job_title=job.job_title,
        match_score=total,
        passed_threshold=total >= prefs.min_match_score,
        hard_rejected=False,
        reject_reasons=[],
        matched_core_skills=matched_core,
        matched_bonus_skills=matched_bonus,
        missing_core_skills=missing_core,
        score_breakdown={
            "role_title": role_score,
            "core_skills": core_score,
            "bonus_skills": bonus_score,
            "hr_activity": hr_score,
            "semantic_adjustment": clamped_semantic,
        },
    )
