# Precision Tailoring & Anti-AI-Exposure Pitch Guide

Guidelines for crafting high-reply-rate 1-to-1 outreach copy and per-target document tailoring specs (`tailor_spec.json`) that pass all 6 deterministic gates in `scripts/audit_guard.py`.

---

## 1. The Truthfulness Contract (Immutable vs. Mutable Fields)

`browser-outreach-harness` enforces a strict programmatic diff (`audit_truthfulness_contract`) between `master_profile.json` and the tailored output before rendering:

| Layer | Fields | Policy |
| :--- | :--- | :--- |
| **Immutable Facts (Locked)** | Candidate `name`, `education` (`school`, `degree`, `major`, `period`), `experiences` (`company`, `period`) | **Zero mutation allowed**. Adding unverified employers, altering dates, or inflating degrees raises `TRUTHFULNESS_IMMUTABLE_CHANGED` (`exit code 2`). |
| **Mutable Framing (Allowed)** | `target_role`, `tailored_summary`, `selected_experience_ids`, `selected_project_ids`, `experience_bullet_overrides`, `skill_Order`, `highlight_bullets` | Reorder modules to put the strongest match in the top 35% visual fold, prune irrelevant experiences to fit strictly 1 A4 page, and align domain terminology with the target description. |

---

## 2. Three-Sentence Cold Pitch Architecture (`80–180` CJK Chars)

Recipients scan mobile outreach previews in **3–5 seconds**. Avoid stiff clichés (`"我对贵司仰慕已久"`, `"本人吃苦耐劳"`) and avoid walls of text (`> 220` chars).

Use the **Bridge -> Quantified Evidence -> Courteous Visual Note** structure:

1. **Sentence 1 — Specific Role Bridge (No Duplicate `"您好"`)**:
   - Name the exact team/scenario from the target description so the recipient immediately sees it is not a mass blast.
   - *Example*: `"针对贵司 AI Agent 产品岗关注的「工作流护栏与评测闭环」，补充两段直接对口的实操产出："`
2. **Sentence 2 — Two Concrete, Quantified Proof Points**:
   - Map 1–2 shipped projects or internships directly to their core requirements with real metrics.
   - *Example*: `"近期独立交付了多智能体确定性审计与自适应节流底座（22项单测与双端CI全绿），并主导过 1,000+ 样本双盲评测集构建与 Badcase 归因迭代。"`
3. **Sentence 3 — Polite Visual Preview & Availability**:
   - Explain the attached 1-page visual preview naturally as a human candidate.
   - *Example*: `"随信附上针对本岗梳理的单页高清简历图供您快速审阅；到岗时间充裕，如方向契合随时可发完整 PDF 简历并约聊！"`

---

## 3. Deterministic Copywriting Red Lines (Hard-Blocked by `audit_guard.py`)

Every `greeting_text`, `tailored_summary`, and rendered visual footer is scanned against four zero-tolerance rules:

1. **Zero Cross-Company Competitor Brand Leaks (`COMPETITOR_BRAND_LEAK` / `COMPETITOR_BRAND_MISATTRIBUTION`)**:
   - Checked against 15 major tech ecosystems in `references/competitor_brand_matrix.json`.
   - Referring to `"贵司的扣子/飞书"` when messaging Tencent, or leaving `"阿里云百炼"` in a tailored headline aimed at ByteDance, triggers an immediate block unless the target description itself explicitly lists that product as a comparative requirement.
2. **Zero AI / Automation Self-Exposure (`AI_BOT_SELF_EXPOSURE`)**:
   - Phrases like `"回复任意消息即可自动发送完整PDF"`, `"AI自动投递"`, `"脚本发送"`, or `"系统自动回复"` destroy human sincerity and invite spam reports. Always write from a genuine first-person human perspective (`"如蒙垂青，您回复后我第一时间奉上完整单页 PDF 简历"`).
3. **Zero Cold-Touch External Drainage (`RAW_PHONE_IN_GREETING` / `WECHAT_QQ_SOLICITATION` / `EXTERNAL_URL_IN_GREETING`)**:
   - Never include 11-digit phone numbers, `"加我微信/VX"`, QQ numbers, or `https://` URLs in the cold opening message — commercial chat portals routinely shadow-hide or restrict accounts that attempt off-platform drainage on message #1. Keep contact metadata cleanly inside the rendered 1-page resume header instead.
4. **Zero Unfilled Template Tokens & Amateur Filenames**:
   - Any leftover `{{company}}`, `[岗位名]`, `TBD`, or filenames like `简历最终版2.pdf` / `> 30` CJK-equivalent units are deterministically rejected. Use `姓名-目标岗位-核心标签.pdf` (e.g., `张明-AI_Agent工程师-3年.pdf`).
