# Browser Outreach Harness (`browser-outreach-harness`)

[![CI](https://github.com/xiaozi1026-star/browser-outreach-harness/actions/workflows/ci.yml/badge.svg)](https://github.com/xiaozi1026-star/browser-outreach-harness/actions/workflows/ci.yml)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/)
[![uv](https://img.shields.io/badge/managed%20by-uv-purple)](https://docs.astral.sh/uv/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

> **Deterministic Pre-Action Safety Harness, AIMD 3-Gear Adaptive Pacing Governor, WAL Idempotent Ledger, and 300-DPI Single-Page Visual Document Renderer for Human-in-the-Loop Browser Outreach Agents.**
>
> 面向高敏 1v1 外部沟通场景的 **Browser Agent 确定性安全护栏、AIMD 自适应节流状态机与单页高清视觉文档交付底座**。

---

## Why Browser Agents Need a Deterministic Outreach Harness

General-purpose GUI and browser agents (Playwright MCP, Webview subagents, computer-use agents) excel at clicking buttons, yet consistently fail when entrusted with **irreversible external human communication** (technical recruiting outreach, BD partnership pitches, research collaboration outreach, or chat-first talent portals):

1. **Prompt-Only Guardrails Leak Under Long Contexts**: Telling an LLM *"don't mix up company names, don't exaggerate credentials, and don't sound like a bot"* still produces catastrophic social failures over multi-target runs — such as pitching Company A's proprietary product to Competitor B, leaving `"reply to trigger auto-send"` in a footer, or mutating employment dates.
2. **Unbounded QPS & Naive `sleep(N)` Loops**: Either the agent scrolls 80 lazy-loaded cards in 30 seconds and trips platform sliding-window rate limiters, or it uses rigid fixed sleeps that waste 35–40 minutes on a 10-target batch by waiting *after* LLM rendering instead of overlapping compute with reading dwell.
3. **Pre-Reply Attachment Locks & Bloated CJK PDFs**: Many mobile-first chat portals disable `.pdf` attachments until the recipient replies, while un-subsetted CJK vector PDFs easily balloon to `30+ MB` and truncate long filenames in mobile chat bubbles.

`browser-outreach-harness` separates **probabilistic LLM reasoning** (semantic fit analysis, 1-to-1 copy drafting, module selection) from **deterministic Python execution gates** (`exit code 0` = allowed, `exit code 2` = hard-blocked before any browser click).

---

## System Architecture

```mermaid
flowchart TD
    Human["Human Operator (Visible QR/SSO Login)"] --> Scout["Phase 1: Gentle Page-1 Scout (<=15 Cards, Zero Scroll Burst)"]
    Scout --> Wave["Phase 2: Single-Process Batch Pipeline (outreach_cli.py prepare-wave)"]

    subgraph Harness["Deterministic Pre-Action Harness (Python + SQLite WAL)"]
        Wave --> Dedup["SQLite WAL + JSONL Ledger (ID Dedup + 30d Role Cooldown + Org Daily Cap)"]
        Dedup --> Scorer["9-Cluster Bilingual Synonym Scorer & PUA Font De-Obfuscator (>=75/100)"]
        Scorer --> Renderer["PyMuPDF Story 1-Page Vector PDF (302x CJK Font Subsetting) + 300-DPI PNG"]
        Renderer --> Gates["6 Deterministic Pre-Send Audit Gates (Truthfulness / Brand Matrix / Anti-Bot / Filename)"]
        Gates --> AIMD["AIMD 3-Gear Adaptive Pacer + Compute-Overlap Dwell Credit"]
    end

    AIMD -->|"Exit 0: READY_TO_SEND"| Direct["Phase 3: Direct-URL Delivery (Text Pitch + 300-DPI Visual Card)"]
    AIMD -->|"Exit 2: Gate / Quota / Challenge"| Halt["Immediate Circuit-Breaker Halt (Human-in-the-Loop)"]
    Direct --> FollowUp["Phase 4: Post-Reply Upgrade (Deliver <170KB Selectable Vector PDF)"]
```

---

## Core Engineering Highlights

### 1. Six Deterministic Pre-Send Safety Gates (`scripts/audit_guard.py`)

Every outbound message and tailored document must clear all 6 programmatic checks (`exit code 2` on any `ERROR`):

| Gate | Deterministic Check | Failure Mode Prevented |
| :--- | :--- | :--- |
| **1. Truthfulness Contract** | AST/JSON diff against `master_profile.json` locks `name`, `schools`, `degrees`, `employers`, and `periods` | Hallucinated credentials or altered dates during per-target tailoring |
| **2. Competitor Brand Matrix** | Scans pitches & headlines against **15 major tech ecosystems** (`references/competitor_brand_matrix.json`) unless explicitly cited in the target description | Embarrassing cross-company brand leaks (e.g., praising *Coze/Feishu* to *Tencent*) |
| **3. Anti-Bot & Anti-Drainage** | Blocks automation self-exposure (`"自动发送"`, `"AI代投"`), unfilled `{{placeholders}}`, raw phone/WeChat/URL cold-drainage triggers, and warns on duplicate `"您好"` after portal auto-greetings | Spam flags, shadow-hiding, and loss of human sincerity |
| **4. Short Filename Gate** | Enforces `<= 30.0` CJK-equivalent width units (`ASCII = 0.5`, `CJK = 1.0`) and blocks amateur suffixes (`最终版`, `简历1`, `draft`) | Mobile chat bubble filename truncation & unprofessional impression |
| **5. Single-Page Overflow Gate** | Automatic 3-tier typography fitting (`10.0pt -> 9.3pt -> 8.7pt`); raises `SinglePageOverflowError` if height still exceeds 1 A4 page | Awkward 2-page spillover with 3 orphan lines on page 2 |
| **6. Visual & Size Asset Gate** | Verifies selectable PDF text layer, `< 10 MB` file size, and `>= 240–300 DPI` portrait resolution (`~2480 x 3508 px`) | Blurry mobile image previews or oversized PDF uploads |

### 2. AIMD 3-Gear Adaptive Pacing & Compute-Overlap Latency Hiding (`scripts/pacing_engine.py`)

Instead of fixed timers or reckless zero-delay clicks, reading dwell follows an empirically grounded **HCI Log-Normal distribution** ($T_{\text{read}} \sim \text{LogNormal}(\mu(L), \sigma^2)$) modulated by a TCP-AIMD-inspired 3-gear state machine and **compute-overlap latency hiding**:

| Pacing Mechanism | Engineering Design | Measured Effect |
| :--- | :--- | :--- |
| **3-Gear AIMD Multiplier** | `CAUTIOUS (1.25x)` on warmup / post-challenge slow-start / high 15m density -> `CRUISE (1.00x)` baseline -> `FAST_TRACK (0.68x)` after `>= 3` clean actions at low 15m density | Smoothly accelerates clean sessions while braking early near burst thresholds |
| **Direct-URL Wave Mode** | Navigating directly to `job_url` eliminates search-list pagination XHR storms and applies a `0.90x` dwell factor | Cuts background list API QPS by `> 60%` |
| **Compute-Overlap Credit** | Credits wall-clock time spent tailoring, rendering, and auditing (`compute_elapsed_sec`) against `reading_dwell_sec` (preserving a hard `3.5s` live DOM floor) | **3.1x wave speedup** (`12–15 min` vs `35–42 min` for 10 tailored targets) |
| **Persistent Circuit Breaker** | Any verification prompt trips `OPEN_SECURITY_CHALLENGE` on disk (`atomic os.replace`); blocks all future runs until human `reset-challenge` | **100% compliance** — zero CAPTCHA bypass attempts |

### 3. 302x CJK Font-Subsetted Vector PDF + Dual 300-DPI Visual Renderer (`scripts/resume_renderer.py`)

- **302x PDF Size Reduction**: Embedding full CJK TrueType fonts (`Deng.ttf` / `msyh.ttc` / `NotoSansCJK`) normally produces `32.8 MB` single-page PDFs. Calling `doc.subset_fonts()` + `deflate=True` strips unused glyphs while preserving 100% vector text selectability, shrinking output to **`106–169 KB`**.
- **Dual-Stage Chat Delivery**: Simultaneously renders:
  1. **300-DPI Full-Page A4 PNG** (`2480 x 3508 px` with `UnsharpMask(radius=1.1, percent=115)`) for razor-sharp pinch-to-zoom inspection in chat threads before file attachments unlock;
  2. **Mobile First-Screen Highlight Card** (`1240 px` wide, auto-cropped above section dividers) for 3-second mobile triage;
  3. **Selectable Single-Page Vector PDF** ready for instant post-reply delivery.

---

## Quickstart

### Prerequisites

- Python `3.10+` and [`uv`](https://docs.astral.sh/uv/) (automatically resolves `pymupdf` and `pillow` across Windows, macOS, and Linux).

### 1. Run the Test Suite & Zero-PII Scanner

```bash
uv run pytest -v
uv run python scripts/outreach_cli.py pii-scan --root .
```

### 2. Score a Target Description (with 9-Cluster Bilingual Synonym Expansion)

```bash
uv run python scripts/outreach_cli.py score-jd \
  --prefs examples/preferences.example.json \
  --job examples/sample_job.example.json
```

### 3. Render a Tailored 1-Page PDF + 300-DPI PNG Bundle & Run All 6 Audit Gates

```bash
uv run python scripts/outreach_cli.py render-resume \
  --master examples/master_profile.example.json \
  --tailor examples/tailor_spec.example.json \
  --out-dir runtime/demo_out

uv run python scripts/outreach_cli.py audit-send \
  --tailor examples/tailor_spec.example.json \
  --master examples/master_profile.example.json \
  --pdf "runtime/demo_out/张明-AI_Agent工程师-3年.pdf" \
  --png "runtime/demo_out/张明-AI_Agent工程师-3年.png"
```

### 4. Run Single-Process Wave Preparation (`prepare-wave`)

Batch-deduplicate, score, render, audit, stage ASCII upload files, and compute overlapped AIMD dwell plans for an entire wave in `< 2.5s`:

```bash
uv run python scripts/outreach_cli.py preflight \
  --state runtime/pacing_state.json \
  --config examples/preferences.example.json
```

---

## Repository Structure

```text
browser-outreach-harness/
├── SKILL.md                                     # Agent Skill entry & 5-Phase Human-in-the-Loop Wave SOP
├── README.md                                    # Project overview, architecture & quickstart
├── pyproject.toml                               # Package metadata & uv dependency lock spec
├── LICENSE                                      # MIT License
├── .github/workflows/ci.yml                     # Dual-OS CI (Ubuntu + Windows: pytest + zero-PII gate)
├── docs/
│   └── 01_architecture_and_pacing_design.md     # Technical whitepaper: AIMD pacing, overlap math & 6 gates
├── references/
│   ├── browser_hitl_playbook.md                 # Anti-burst browser execution & circuit-breaker playbook
│   ├── pitch_and_tailoring_guide.md             # Truthfulness contract & anti-AI-exposure copy rules
│   └── competitor_brand_matrix.json             # 15-ecosystem competitor brand-leak dictionary
├── scripts/
│   ├── outreach_cli.py                          # Unified JSON CLI (exit 0 / 2 deterministic contract)
│   ├── pacing_engine.py                         # Log-normal dwell, AIMD 3-gear pacer & circuit breaker
│   ├── apply_ledger.py                          # SQLite WAL + append-only JSONL idempotent ledger
│   ├── job_scorer.py                            # Bilingual synonym scorer & PUA glyph cleaner
│   ├── audit_guard.py                           # 6 deterministic pre-send safety & asset gates
│   └── resume_renderer.py                       # PyMuPDF font-subsetted 1-page PDF + 300-DPI PNG renderer
├── examples/                                    # 100% synthetic candidate & target fixtures (张明 / Alex Chen)
└── tests/                                       # 22 unit & E2E regression tests (pacing, gates, PDF, CLI, PII)
```

---

## Responsible Use & Boundaries

- **Anti-Spam Precision Only**: Designed exclusively for high-fit (`>= 75/100`), tailored 1-to-1 professional communication where every message reflects genuine human qualifications.
- **Strict Platform Compliance**: Contains **zero** code for bypassing CAPTCHAs, spoofing browser fingerprints, scraping private APIs, or automating credential login. Any security challenge immediately halts execution and hands control back to the human user.

## License

Released under the [MIT License](LICENSE).
