"""Tests for filename gate, brand leak guard, greeting guard, truthfulness, and JD scorer."""

from __future__ import annotations

import json
from pathlib import Path

from scripts.audit_guard import (
    audit_competitor_brand_leaks,
    audit_greeting_text,
    audit_truthfulness_contract,
    compute_cjk_equiv_length,
    suggest_safe_filename,
    validate_short_filename,
)
from scripts.job_scorer import CandidatePreferences, JobPosting, score_job_posting

EXAMPLES_DIR = Path(__file__).resolve().parent.parent / "examples"


def test_short_filename_length_and_draft_blocking() -> None:
    ok_name = "张明-AI_Agent架构师-3年.pdf"
    assert compute_cjk_equiv_length(ok_name) <= 30.0
    assert validate_short_filename(ok_name).passed is True

    too_long = "张明-企业级大模型智能体多模态平台资深架构研发工程师-上海三年工作经验.pdf"
    res_long = validate_short_filename(too_long)
    assert res_long.passed is False
    assert any(i.code == "FILENAME_TOO_LONG" for i in res_long.issues)

    draft_name = "张明-简历最终版.pdf"
    res_draft = validate_short_filename(draft_name)
    assert res_draft.passed is False
    assert any(i.code == "FILENAME_UNPROFESSIONAL" for i in res_draft.issues)

    suggested = suggest_safe_filename(
        "张明",
        "企业级大模型智能体多模态平台资深架构研发工程师",
        "3年",
        ext=".pdf",
    )
    assert compute_cjk_equiv_length(suggested) <= 30.0
    assert validate_short_filename(suggested).passed is True


def test_competitor_brand_leak_guard() -> None:
    # Applying to Tencent, accidentally left ByteDance's Coze/Feishu in greeting
    leak_res = audit_competitor_brand_leaks(
        target_company="腾讯科技有限公司",
        texts_to_check={
            "greeting_text": "您好！我熟悉贵司的扣子与飞书多维表Agent搭建，期待加入腾讯混元团队。",
            "tailored_role_title": "AI Agent工程师",
            "tailored_summary": "具备多智能体经验。",
        },
        jd_text="负责腾讯云与混元大模型智能体研发。",
    )
    assert leak_res.passed is False
    codes = {i.code for i in leak_res.issues}
    assert "COMPETITOR_BRAND_MISATTRIBUTION" in codes or "COMPETITOR_BRAND_LEAK" in codes

    # Clean greeting referencing target company's own stack passes cleanly
    clean_res = audit_competitor_brand_leaks(
        target_company="腾讯科技有限公司",
        texts_to_check={
            "greeting_text": "您好！看到贵司在招AI Agent研发工程师，我有3年Python与Multi-Agent落地经验。",
            "tailored_role_title": "AI Agent工程师",
            "tailored_summary": "专注多智能体编排与RAG优化。",
        },
        jd_text="负责腾讯云与混元大模型智能体研发。",
    )
    assert clean_res.passed is True


def test_greeting_anti_spam_and_truthfulness_contract() -> None:
    bad_greeting = "加我微信 vx: demo123，或者打13800138000聊，https://example.com，{{company}}"
    g_res = audit_greeting_text(bad_greeting)
    assert g_res.passed is False
    codes = {i.code for i in g_res.issues}
    assert "RAW_PHONE_IN_GREETING" in codes
    assert "WECHAT_QQ_SOLICITATION" in codes
    assert "EXTERNAL_URL_IN_GREETING" in codes
    assert "GREETING_UNFILLED_PLACEHOLDER" in codes

    master = json.loads((EXAMPLES_DIR / "master_profile.example.json").read_text(encoding="utf-8"))
    mutated = json.loads((EXAMPLES_DIR / "master_profile.example.json").read_text(encoding="utf-8"))
    mutated["education"][0]["school"] = "虚构顶级名校"
    mutated["experiences"][0]["period"] = "2018.01 - 至今"

    t_res = audit_truthfulness_contract(master, mutated)
    assert t_res.passed is False
    t_codes = {i.code for i in t_res.issues}
    assert "TRUTHFULNESS_EDUCATION_FABRICATION" in t_codes
    assert "TRUTHFULNESS_EXPERIENCE_MUTATION" in t_codes


def test_job_scorer_filters_outsourcing_and_scores_high_fit() -> None:
    prefs = CandidatePreferences(
        target_cities=["上海", "杭州"],
        min_monthly_salary_k=25,
        reject_outsourcing=True,
        blacklisted_companies=["坏公司"],
        must_have_any_keywords=["Agent", "大模型", "RAG"],
        core_skills=["Python", "Agent", "RAG", "LangGraph", "MCP"],
        bonus_skills=["评测", "Redis"],
        target_role_keywords=["Agent", "大模型"],
        min_match_score=75.0,
    )

    outsource_job = JobPosting(
        job_id="bad_1",
        company="某软件有限公司",
        job_title="AI Agent 开发",
        city="上海",
        salary_text="30-40K",
        jd_text="项目为银行驻场外包，华为OD模式，需要 Python 和 Agent。",
    )
    res_bad = score_job_posting(outsource_job, prefs)
    assert res_bad.hard_rejected is True
    assert res_bad.passed_threshold is False

    good_raw = json.loads((EXAMPLES_DIR / "sample_job.example.json").read_text(encoding="utf-8"))
    good_job = JobPosting(**{k: good_raw[k] for k in ("job_id", "company", "job_title", "city", "salary_text", "jd_text", "hr_active_hint")})
    res_good = score_job_posting(good_job, prefs)
    assert res_good.hard_rejected is False
    assert res_good.passed_threshold is True
    assert res_good.match_score >= 85.0


def test_ai_bot_self_exposure_and_duplicate_hello_checks() -> None:
    bot_exposed = "针对贵司AI岗位补充自荐：我有3年多智能体开发经验，回复任意消息即可自动发送完整PDF简历！"
    r_bot = audit_greeting_text(bot_exposed)
    assert r_bot.passed is False
    assert any(i.code == "AI_BOT_SELF_EXPOSURE" for i in r_bot.issues)

    dup_hello = "您好！看到贵司在招AI产品经理，我有3年多智能体与RAG检索优化经验，先附一页高清简历图供查阅！"
    r_dup = audit_greeting_text(dup_hello)
    assert r_dup.passed is True
    assert any(i.code == "WARN_DUPLICATE_HELLO_AFTER_AUTOGREET" for i in r_dup.issues)

    bridge_clean = "针对贵司AI产品方向补充自荐：我有3年多智能体与RAG检索优化经验，先附一页高清简历图供查阅，期待沟通！"
    r_clean = audit_greeting_text(bridge_clean)
    assert r_clean.passed is True
    assert len(r_clean.issues) == 0


def test_bilingual_synonyms_pua_salary_and_pure_annotation_filter() -> None:
    prefs = CandidatePreferences(
        target_cities=["上海", "深圳"],
        min_monthly_salary_k=25,       # Full-time monthly floor should NOT kill 元/天 internships!
        min_daily_salary_rmb=180,      # Internship daily floor
        reject_outsourcing=True,
        reject_pure_annotation=True,
        enable_synonyms=True,
        must_have_any_keywords=["Agent", "Eval"],
        core_skills=["Agent", "RAG", "Eval", "用户研究", "数据分析"],
        bonus_skills=["Workflow", "Prompt"],
        target_role_keywords=["PM", "Agent"],
        min_match_score=75.0,
    )

    # Pure Chinese JD + daily internship wage -> matches English config tokens via SYNONYM_CLUSTERS!
    cn_intern_job = JobPosting(
        job_id="cn_intern_01",
        company="星云智能",
        job_title="AI智能体产品经理实习生",
        city="上海",
        salary_text="250-350元/天",
        hr_active_hint="今日活跃",
        jd_text="负责多智能体产品规划、需求洞察与用户访谈，搭建知识库检索增强与自动化流程，设计测试用例与效果验证指标体系，结合提示词迭代与漏斗分析持续优化体验。",
    )
    res_cn = score_job_posting(cn_intern_job, prefs)
    assert res_cn.hard_rejected is False
    assert res_cn.passed_threshold is True
    assert res_cn.match_score >= 85.0

    # PUA-obfuscated salary digits from platform DOM should not trigger false salary rejection
    pua_job = JobPosting(
        job_id="pua_01",
        company="星云智能",
        job_title="AI产品经理实习生",
        city="深圳",
        salary_text="\ue032\ue030\ue030-\ue033\ue035\ue030元/天",
        jd_text=cn_intern_job.jd_text,
    )
    assert score_job_posting(pua_job, prefs).hard_rejected is False

    # Pure data-annotation title is rejected when reject_pure_annotation=True
    label_job = JobPosting(
        job_id="ann_01",
        company="某视频平台",
        job_title="多模态大模型数据标注/质检实习生",
        city="上海",
        salary_text="200-250元/天",
        jd_text="负责多模态智能体数据标注与质检测试集。",
    )
    res_ann = score_job_posting(label_job, prefs)
    assert res_ann.hard_rejected is True
    assert any("annotation" in r for r in res_ann.reject_reasons)
