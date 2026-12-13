---
name: browser-outreach-harness
description: >-
  Deterministic safety harness, AIMD three-gear adaptive pacing governor,
  SQLite WAL idempotent ledger, six-gate pre-send auditor, and 300-DPI
  single-page PDF/PNG visual document renderer for human-in-the-loop browser
  outreach agents. Use whenever orchestrating precision 1-to-1 outreach,
  tailored profile/proposal delivery, or chat-first portal interactions that
  require strict anti-spam rate governance, competitor brand-leak prevention,
  truthfulness verification, and human-verified circuit breakers.
---

# Browser Outreach Harness (`browser-outreach-harness`)

A deterministic **Pre-Action Safety & Pacing Harness** for human-in-the-loop browser agents executing high-stakes 1-to-1 external communication (technical recruiting outreach, BD partnerships, advisor/researcher cold outreach, and chat-first talent portals).

Instead of relying on fragile prompt instructions to "be careful and go slow", every irreversible browser side-effect is gated by deterministic Python CLI checks (`exit code 0` = allowed, `exit code 2` = blocked by safety gate or circuit breaker).

---

## Non-Negotiable Safety & Ethics Invariants

1. **Human-Authenticated & Anti-Spam Precision Only**:
   - The human user logs in manually in their visible browser session. Never store, scrape, or transmit credentials or session cookies.
   - Enforce a high match threshold (`min_match_score >= 75.0` by default). Low-fit targets are skipped and recorded as `SKIPPED_LOW_MATCH` rather than spammed.
2. **Zero CAPTCHA / Anti-Bot Evasion**:
   - Never solve, click through, wait out, or bypass any CAPTCHA, slider, SMS challenge, or anomalous security prompt.
   - Immediately execute `trip-challenge` to lock the persistent circuit breaker (`OPEN_SECURITY_CHALLENGE`), stop all browser actions, and notify the human operator.
3. **Truthfulness Contract & Zero Brand Leakage**:
   - Never fabricate or mutate immutable profile facts (`name`, `education`, `employers`, `dates`). Only reorder existing evidence, select relevant projects, and align terminology.
   - Never send a pitch or rendered document unless `audit-send` (or `prepare-wave`) passes all 6 deterministic gates with `0` errors.

---

## Quick CLI Reference (`scripts/outreach_cli.py`)

Run all commands from the repository root via `uv run python scripts/outreach_cli.py <subcommand>`:

| Subcommand | Purpose | Exit Codes |
| :--- | :--- | :--- |
| `preflight` | Check circuit breaker state and rolling `15m / 1h / 24h` quota budgets | `0` ok, `2` halted |
| `prepare-wave` | **Recommended**: Single-process batch dedup, bilingual synonym scoring, 1-page PDF + 300-DPI PNG rendering, 6-gate audit, ASCII upload staging, and compute-overlap adaptive pacing | `0` ready, `2` none ready |
| `score-jd` | Score a single target description against hard filters & bilingual synonym clusters | `0` pass, `2` skip |
| `render-resume` | Render font-subsetted 1-page vector PDF + 300-DPI PNG + mobile highlight card | `0` pass, `2` overflow/fail |
| `audit-send` | Run 6 deterministic pre-send gates (brand leak, bot-exposure, truthfulness, filename, DPI) | `0` pass, `2` blocked |
| `plan-pace` | Compute AIMD 3-gear log-normal reading dwell minus `compute_elapsed_sec` overlap credit | `0` ok, `2` blocked |
| `record-pace` | Record completed `VIEW_SKIP` or `APPLY_SUCCESS` and update gear/fatigue state | `0` ok |
| `ledger-check` / `ledger-record` | Query or persist idempotent outreach state in SQLite WAL + append-only JSONL | `0` eligible, `2` duplicate |
| `trip-challenge` / `reset-challenge` | Trip persistent circuit breaker on security prompt, or reset after human resolution | `2` tripped / `0` reset |
| `pii-scan` | Scan repository files for accidental phone, email, ID, or local home-path leaks | `0` clean, `2` leak found |

---

## Standard 5-Phase Human-in-the-Loop Wave SOP

### Phase 0: Workspace & Runtime Initialization

Keep user runtime profiles, rendered files, and ledgers inside gitignored `runtime/`:

```bash
uv run python scripts/outreach_cli.py preflight \
  --state runtime/pacing_state.json \
  --config runtime/preferences.json
```

If `preflight` exits with `2`, stop immediately and report the quota or circuit-breaker status to the user.

### Phase 1: Gentle Page-1 Scout (`<= 15` Targets per Wave)

Follow [references/browser_hitl_playbook.md](references/browser_hitl_playbook.md):
1. Verify the user's browser tab is authenticated and free of verification overlays.
2. Collect **at most 12–15 visible cards** from the current first screen (never trigger rapid multi-page infinite-scroll bursts).
3. Extract structured target metadata (`job_id`, `company`, `job_title`, `city`, `salary_text`, `jd_text`, `recruiter_name`, `job_url`) and draft per-target `tailor` specs following [references/pitch_and_tailoring_guide.md](references/pitch_and_tailoring_guide.md) into `runtime/wave_manifest.json`.

### Phase 2: Single-Process Batch Preparation (`prepare-wave`)

Run one batch command to score, deduplicate, render tailored 1-page PDFs + 300-DPI PNGs, audit all 6 safety gates, stage ASCII filenames for browser upload, and calculate compute-overlapped dwell times:

```bash
uv run python scripts/outreach_cli.py prepare-wave \
  --manifest runtime/wave_manifest.json \
  --master runtime/master_profile.json \
  --config runtime/preferences.json \
  --state runtime/pacing_state.json \
  --db runtime/apply_ledger.sqlite \
  --out-dir runtime/resumes \
  --stage-dir runtime/uploads
```

Inspect each item's `"action"` in the JSON output:
- `SKIP_DUPLICATE` / `SKIP_LOW_MATCH`: Record to ledger if needed; do not initiate outreach.
- `BLOCKED_AUDIT_FAILURE`: Inspect `audit.issues` (e.g. `COMPETITOR_BRAND_LEAK`, `AI_BOT_SELF_EXPOSURE`, `TRUTHFULNESS_IMMUTABLE_CHANGED`), fix the copy, and re-run before touching the browser.
- `READY_TO_SEND`: Proceed to Phase 3.

### Phase 3: 3-Gear Adaptive Direct-URL Delivery

For each `READY_TO_SEND` item:
1. Re-check `preflight` before navigating.
2. Navigate directly to `item["job_url"]` (zero search-list re-query QPS) and wait `item["pacing"]["remaining_dwell_sec"]` while inspecting the page naturally.
3. Initiate the conversation thread:
   - If the portal automatically fires a preset greeting upon opening the thread, send the tailored supplement pitch **without** repeating `"您好！"` (bridge naturally, e.g. `"针对贵司【岗位】补充两点高度契合的实践……"`).
   - Attach the staged 300-DPI single-page PNG (`item["render"]["staged_png_path"]`) when file attachments are locked prior to recipient reply.
4. Immediately persist state in both the pacing engine and idempotent ledger:

```bash
uv run python scripts/outreach_cli.py record-pace \
  --state runtime/pacing_state.json \
  --config runtime/preferences.json \
  --action APPLY_SUCCESS

uv run python scripts/outreach_cli.py ledger-record \
  --db runtime/apply_ledger.sqlite \
  --job-id "<JOB_ID>" \
  --company "<COMPANY>" \
  --title "<TITLE>" \
  --status APPLIED \
  --score 88.5 \
  --png-name "<PNG_FILENAME>" \
  --pdf-name "<PDF_FILENAME>" \
  --url "<JOB_URL>"
```

5. If `pacing.take_micro_break` is `true`, pause for `pacing.micro_break_sec` (`25–55s` light stretch or `95–180s` deep break) and record `--micro-break`.

### Phase 4: Replied Thread Follow-Up Sweep

At the end of a wave, inspect recent active threads where a recipient has replied and unlocked document attachment delivery:
- Upload the matching selectable-text vector single-page PDF (`<30` CJK-unit short filename, `~110–170 KB` font-subsetted) and update the ledger status to `PDF_SENT`.

---

## Further Reading

- Architecture, HCI log-normal dwell math & AIMD 3-gear state machine: [docs/01_architecture_and_pacing_design.md](docs/01_architecture_and_pacing_design.md)
- Human-in-the-loop browser execution & circuit-breaker rules: [references/browser_hitl_playbook.md](references/browser_hitl_playbook.md)
- Tailoring contract & anti-AI-exposure pitch patterns: [references/pitch_and_tailoring_guide.md](references/pitch_and_tailoring_guide.md)
- 15-ecosystem competitor brand-leak dictionary: [references/competitor_brand_matrix.json](references/competitor_brand_matrix.json)
