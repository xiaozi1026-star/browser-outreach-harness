# Deterministic Pre-Action Governance & AIMD Adaptive Pacing for Browser Outreach Agents

## 1. Problem Formulation: Why GUI Agents Fail at External Outreach

Autonomous browser agents operate in environments with **asymmetric side-effect costs**. Reading a DOM node is reversible and zero-cost; clicking *"Send"* on an external recruiting, business development, or academic communication portal executes an **irreversible social and account-reputation transaction**.

Empirical failure analysis across open-source browser automation workflows reveals four structural failure classes:

1. **Context Contamination & Brand Misattribution**: Across a 10-target session, LLM context windows retain tokens from earlier targets, leaking Competitor A's product names into pitches sent to Company B or inadvertently mutating factual resume dates.
2. **Automation Self-Exposure**: Unchecked LLM copy or template footers frequently emit phrases like *"reply any message to trigger automatic PDF delivery"*, immediately signaling insincere bot usage to human recipients.
3. **Bimodal Pacing Pathologies**:
   - *Burst Pathology*: Scraping 60–100 lazy-loaded search cards in `< 60s` or clicking at fixed `2.0s` intervals creates zero-variance inter-arrival spikes ($\sigma \approx 0$) that trip sliding-window anti-abuse detectors.
   - *Serial Wait Pathology*: Naive human-emulation scripts run `sleep(25)` *after* spending `18s` generating and rendering documents, inflating a 10-target run to `40+ minutes`.
4. **Channel Format Mismatch**: Chat-first mobile portals often block `.pdf` attachments prior to recipient reply, while raw CJK vector PDFs without font subsetting exceed `30 MB`.

`browser-outreach-harness` addresses all four failure classes through **Pre-Action Deterministic Gatekeeping** (`scripts/audit_guard.py`), **AIMD + Compute-Overlap Log-Normal Pacing** (`scripts/pacing_engine.py`), **Dual-Mode 300-DPI Visual Rendering** (`scripts/resume_renderer.py`), and **Cross-Session WAL Idempotency** (`scripts/apply_ledger.py`).

---

## 2. HCI Log-Normal Dwell & AIMD 3-Gear Congestion Control

### 2.1 Empirically Grounded Log-Normal Reading Time

Human document inspection times in HCI eye-tracking literature follow a right-skewed **Log-Normal distribution** rather than a Uniform or Gaussian timer (which can produce unnaturally symmetric intervals or negative tails).

Given target text length $L$ (in characters) and match score $S \in [0, 100]$:
- For **low-match skips** ($S < S_{\min}$), a human skims headlines and salary bands before moving on:
  $$T_{\text{base}} = \text{clip}\!\left(3.2 + \frac{L}{260},\; 3.5,\; 9.5\right)$$
- For **high-match tailored outreach** ($S \ge S_{\min}$), a human reads responsibilities and cross-checks fit:
  $$T_{\text{base}} = \text{clip}\!\left(7.5 + \frac{L}{85},\; 9.5,\; 26.0\right)$$

With dispersion $\sigma = 0.26$, we set $\mu = \ln(T_{\text{base}}) - 0.5\sigma^2$ so $\mathbb{E}[T] = T_{\text{base}}$, sample $T_{\text{raw}} \sim \text{LogNormal}(\mu, \sigma^2)$, and apply bounded clamping.

### 2.2 AIMD Three-Gear State Machine

Inspired by TCP Additive-Increase / Multiplicative-Decrease (AIMD), `PacingEngine` dynamically selects a gear multiplier $G \in \{1.25, 1.00, 0.68\}$ based on rolling 15-minute action density $U_{15\text{m}} / C_{15\text{m}}$, warmup status, and consecutive clean actions $N_{\text{clean}}$:

| Gear | Multiplier $G$ | Activation Condition | Operational Role |
| :--- | :---: | :--- | :--- |
| `CAUTIOUS` | `1.25x` | `warmup_mode=True`, or first 2 actions after `reset-challenge`, or $U_{15\text{m}} \ge C_{15\text{m}} - 1$ | Slow-start & pre-cap braking |
| `CRUISE` | `1.00x` | Default initial state (`0..2` clean actions, moderate 15m load) | Standard human reading cadence |
| `FAST_TRACK` | `0.68x` | $N_{\text{clean}} \ge 3$, circuit `CLOSED`, and $U_{15\text{m}} \le \lfloor 0.5 \cdot C_{15\text{m}} \rfloor$ | Low-QPS steady-state acceleration |

When paired with **Direct-URL Wave Navigation** (`direct_url_mode=True`, multiplier $D = 0.90$, eliminating search-list re-query XHRs), effective planned dwell becomes:

$$T_{\text{planned}} = \max\!\left(T_{\text{floor}},\; T_{\text{raw}} \cdot G \cdot D\right)$$

### 2.3 Compute-Overlap Latency Hiding (`compute_elapsed_sec`)

When a human candidate already has a target tab open while reviewing and exporting their tailored 1-page resume, that elapsed wall-clock compute time $\Delta t_{\text{compute}}$ *is* real page dwell time. `plan_interaction` credits $\Delta t_{\text{compute}}$ directly while enforcing a hard minimum live-DOM inspection floor ($T_{\text{live\_min}} = 3.5\text{s}$ for outreach, $1.5\text{s}$ for skips):

$$T_{\text{remaining}} = \max\!\left(T_{\text{live\_min}},\; T_{\text{planned}} - \Delta t_{\text{compute}}\right)$$

Combined with single-process batch preparation (`outreach_cli.py prepare-wave`), a 10-target tailored wave drops from **35–42 minutes** (serial per-item CLI + uncredited sleeps) to **12–15 minutes** (**~3.1x speedup**) while preserving natural inter-action variance and rolling `15m / 1h / 24h` quota ceilings (`6 / 18 / 45` default).

---

## 3. Dual-Mode Visual Rendering & 302x CJK Font Subsetting

`scripts/resume_renderer.py` compiles structured JSON profiles (`master_profile.json` + `tailor_spec.json`) through PyMuPDF's `Story` HTML/CSS layout engine with cross-platform CJK font discovery (Windows `Deng.ttf` / `msyh.ttc`, macOS `PingFang.ttc`, Linux `NotoSansCJK` / `WenQuanYi`):

1. **Automatic 3-Tier Single-Page Fitting**: Sequentially tests `normal (10.0pt)` -> `compact (9.3pt)` -> `tight (8.7pt)` typography tiers against an exact single A4 content rectangle (`595 x 842 pt` minus margins). If `more != 0` even at `8.7pt`, `SinglePageOverflowError` halts rendering rather than emitting a broken 2-page document.
2. **302x Font Subsetting**: Raw CJK font embedding writes full 20,000-glyph tables (`~32.8 MB` per 1-page PDF). Running `doc.subset_fonts()` + `doc.tobytes(garbage=4, deflate=True)` trims the embedded font stream to only used glyphs, producing **`106–169 KB`** vector PDFs with full copyable text.
3. **300-DPI Unsharp-Mask PNG & First-Screen Highlight Card**: Rasterizes the single A4 page at `300 DPI` (`2480 x 3508 px`) with subtle unsharp masking (`radius=1.1, percent=115, threshold=2`) and generates a `1240 px` wide top-fold Highlight Card for instant mobile preview.

---

## 4. SQLite WAL Idempotency & Persistent Circuit Breaker

- **Triple-Key Deduplication (`scripts/apply_ledger.py`)**:
  1. Primary `job_id` uniqueness (`SKIPPED_DUPLICATE` across restarts);
  2. Normalized `(company, job_title, city)` fingerprint with configurable `30-day` cooldown (catches re-uploaded duplicate postings with new IDs);
  3. Per-organization daily cap (`max_same_company_per_day = 2`) so an agent never floods multiple recruiters at the same firm on the same day.
  4. Dual-written to SQLite (`PRAGMA journal_mode=WAL`) and append-only `apply_ledger.jsonl` for effortless human auditing.
- **Persistent Atomic Circuit Breaker (`scripts/pacing_engine.py`)**:
  - Any detected verification prompt invokes `trip_security_challenge()`, atomically writing `circuit_state = "OPEN_SECURITY_CHALLENGE"` via `tempfile + os.replace`.
  - All subsequent `preflight`, `plan-pace`, and `prepare-wave` invocations return `exit code 2` until the human operator resolves the prompt in their browser and executes `reset-challenge`.
