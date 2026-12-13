# Human-in-the-Loop Browser Execution Playbook

Operational guardrails for pairing a browser automation subagent (Playwright / Webview / MCP DevTools) with `browser-outreach-harness`.

---

## 1. Authentication & Session Ownership

- **Human Login Only**: Always ask the user to complete QR/SSO authentication in their visible browser pane before starting a session.
- **Zero Credential Persistence**: Never request passwords, SMS verification codes, or raw cookie exports in chat or config files.
- **Session Health Check**: Before Phase 1 scouting, confirm the active page displays an authenticated workspace header and zero security challenge overlays.

---

## 2. Anti-Burst Navigation Rules (Learned from Real Portal Telemetry)

Modern web portals score behavioral burstiness far more aggressively on **list-scrolling and search-API fan-out** than on calm detail-page reading:

1. **Page-1 Gentle Scout (`<= 15` Cards)**:
   - Never write loops that scroll 50–100 lazy-loaded list cards in `< 60s`. Rapid pagination triggers sliding-window API rate limiters before a single message is sent.
   - Read only the current viewport + 1–2 gentle human-paced scrolls (`12–15` cards maximum per wave), extract direct detail URLs, and close the list loop.
2. **Direct-URL Wave Delivery (`--direct-url`)**:
   - Once `prepare-wave` selects `READY_TO_SEND` targets, navigate straight to each target's detail URL (`job_url`) instead of returning to the search list and re-filtering.
   - Direct-URL navigation eliminates `60%+` of background XHR traffic and safely unlocks the `0.90x` direct-navigation dwell factor in `PacingEngine`.
3. **Keep Browser Action Scripts Minimal**:
   - Execute one clear UI intent per step (navigate -> dwell & read -> open thread -> paste audited text -> upload staged PNG).
   - Do not embed giant heuristic scraping loops or verification-keyword regexes inside UI click scripts.

---

## 3. Handling Chat-First Portal Mechanics

### A. Auto-Greeting Bridge Pattern
Many chat-first recruiting and BD portals automatically send a short user-configured greeting (`"您好，希望能和您进一步沟通。"`) the instant the **"Start Chat"** button is clicked.
- **Bad Pattern (Exposes Automation)**: Sending a second message 3 seconds later that starts with `"您好！看到贵司在招……"` — resulting in two consecutive `"您好"` bubbles.
- **Recommended Pattern**:
  1. Help the user set a clean, polite 1-sentence default portal greeting once.
  2. Start the tailored follow-up pitch with a **natural continuation bridge** (`"针对贵司【岗位名称】核心关注的方向，补充两点高度契合的实操产出：……"`).
  3. `audit_guard.py` automatically flags leading `"您好/你好"` as `WARN_DUPLICATE_HELLO_AFTER_AUTOGREET` to remind the agent before sending.

### B. Pre-Reply Attachment Lock & Dual Visual Delivery
When a portal restricts `.pdf` / `.docx` file attachments until the recipient replies:
1. **Cold First Touch**: Send the tailored 3-sentence text pitch + **300-DPI single-page PNG** (`2480x3508px`, crisp Unsharp-Mask vector typography so mobile zooming is razor-sharp) or the **Mobile First-Screen Highlight Card** (`1240px` wide).
2. **ASCII Upload Staging (`--stage-dir`)**: Some browser file-chooser sandboxes normalize or strip CJK filenames during `setInputFiles`. Pass `--stage-dir <upload_dir> --stage-slug <ascii_slug>` to `render-resume` or `prepare-wave` so an ASCII-safe staged copy (`resume_wave_01_300dpi.png`) is ready for upload while preserving the `<30` CJK-unit short filename on the local archive PDF.
3. **Post-Reply Upgrade**: Once the recipient replies, send the font-subsetted selectable-text single-page PDF (`~110–170 KB`) so ATS parsers and desktop reviewers can click links and copy text.

---

## 4. Circuit Breaker & Emergency Halt Protocol

If **any** of the following events occur at any step:
- A CAPTCHA, slider puzzle, image-click challenge, or SMS verification modal appears;
- An HTTP `403` / `429` or abnormal redirect to a verification URL occurs;
- The portal displays a rate-limit toast (`"操作过于频繁"`, `"今日沟通次数已达上限"`):

**Mandatory Immediate Action**:
1. Do **not** retry, refresh repeatedly, or attempt to interact with the challenge widget.
2. Run:
   ```bash
   uv run python scripts/outreach_cli.py trip-challenge \
     --state runtime/pacing_state.json \
     --reason "Verification modal observed during wave delivery" \
     --url "<CURRENT_PAGE_URL>"
   ```
3. Record `HALTED_CHALLENGE` in `apply_ledger.sqlite` and pause cleanly for the human user.
4. Only after the human user resolves the prompt in their browser and confirms should `reset-challenge` be called — which automatically places `PacingEngine` into `CAUTIOUS` slow-start gear (`1.25x` dwell) for the first 2 resumed actions.
