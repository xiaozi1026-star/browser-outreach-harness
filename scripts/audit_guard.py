"""Deterministic safety & anti-embarrassment audit gates for browser outreach workflows.

Hard Gates Enforced:
1. Short Filename Gate (`<= 30.0` CJK-equivalent units, `<= 60` raw chars, clean naming,
   zero illegal chars or amateur suffixes like '最终版'/'简历1').
2. Cross-Company Competitor Brand Leak Gate (blocks competitor company/product names from
   leaking into greetings, tailored headlines, or summaries aimed at `target_company`).
3. Greeting Anti-Spam & Platform Compliance Gate (blocks unfilled template placeholders,
   raw phone/WeChat/QQ/URL drainage triggers that cause instant anti-spam blocks, and
   extreme lengths).
4. Truthfulness Contract Gate (verifies immutable facts—name, schools, degrees, employers,
   and employment dates—were never fabricated or mutated during per-JD tailoring).
5. Rendered Asset Gate (verifies PDF is strictly 1 page with selectable text and PNG meets
   240-300 DPI mobile-legible resolution).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
from pathlib import Path
import re
from typing import Any

import PIL.Image
import pymupdf

DEFAULT_BRAND_MATRIX_PATH = (
    Path(__file__).resolve().parent.parent / "references" / "competitor_brand_matrix.json"
)

ILLEGAL_FILENAME_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
UNPROFESSIONAL_FILENAME_TOKENS = (
    "最终版",
    "最后版",
    "终版",
    "修改版",
    "副本",
    "未命名",
    "新建",
    "简历1",
    "简历2",
    "final",
    "copy",
    "draft",
    "untitled",
)

UNFILLED_PLACEHOLDER_PATTERNS = (
    re.compile(r"\{\{[^}]*\}\}"),
    re.compile(r"\[(?:公司|公司名|岗位|职位|姓名|HR|贵司|目标岗位)[^\]]*\]"),
    re.compile(r"<(?:公司|岗位|职位|company|role|name)[^>]*>", re.IGNORECASE),
    re.compile(r"(?:XXX公司|XX公司|某公司|TODO|TBD)", re.IGNORECASE),
)

# chat-first outreach platform instant-restriction anti-drainage patterns in cold first greetings
COLD_GREETING_DRAINAGE_PATTERNS = (
    (
        "RAW_PHONE_IN_GREETING",
        re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)"),
        "Cold greeting contains a 11-digit mobile number (high risk of platform anti-drainage warning).",
    ),
    (
        "WECHAT_QQ_SOLICITATION",
        re.compile(
            r"(?:加我微信|加微信|微信号|vx[:：\s]|wechat[:：\s]|威信|加我qq|qq号)",
            re.IGNORECASE,
        ),
        "Cold greeting solicits WeChat/QQ directly on first message (triggers platform anti-spam block).",
    ),
    (
        "EXTERNAL_URL_IN_GREETING",
        re.compile(r"https?://\S+", re.IGNORECASE),
        "Cold greeting contains an external URL (frequently intercepted or shadow-hidden before reply).",
    ),
    (
        "AI_BOT_SELF_EXPOSURE",
        re.compile(
            r"(?:自动发送|自动投递|AI代投|AI自动投|脚本发送|脚本投递|机器人回复|自动回复您|批量群发|群发脚本)",
            re.IGNORECASE,
        ),
        "Greeting exposes automated bot/auto-send behavior to HR (destroys candidate sincerity and risks spam report).",
    ),
)

GENERIC_DUPLICATE_HELLO_RE = re.compile(r"^(?:您好|你好)[！!，,\s]")


@dataclass
class AuditIssue:
    """Single deterministic rule violation or warning."""

    code: str
    severity: str  # "ERROR" | "WARNING"
    field: str
    message: str
    evidence: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class AuditReport:
    """Aggregated deterministic audit outcome."""

    passed: bool
    issues: list[AuditIssue] = field(default_factory=list)
    metrics: dict[str, Any] = field(default_factory=dict)

    def add_error(self, code: str, field_name: str, message: str, evidence: str = "") -> None:
        self.issues.append(
            AuditIssue(
                code=code,
                severity="ERROR",
                field=field_name,
                message=message,
                evidence=evidence,
            )
        )
        self.passed = False

    def add_warning(self, code: str, field_name: str, message: str, evidence: str = "") -> None:
        self.issues.append(
            AuditIssue(
                code=code,
                severity="WARNING",
                field=field_name,
                message=message,
                evidence=evidence,
            )
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "error_count": sum(1 for i in self.issues if i.severity == "ERROR"),
            "warning_count": sum(1 for i in self.issues if i.severity == "WARNING"),
            "issues": [i.to_dict() for i in self.issues],
            "metrics": self.metrics,
        }


def compute_cjk_equiv_length(text: str) -> float:
    """Compute chat-first outreach platform filename display weight: non-ASCII=1.0, ASCII=0.5."""
    total = 0.0
    for ch in text:
        total += 0.5 if ord(ch) < 128 else 1.0
    return round(total, 2)


def suggest_safe_filename(
    candidate_name: str,
    target_role: str,
    experience_tag: str = "",
    ext: str = ".pdf",
    max_cjk_units: float = 30.0,
) -> str:
    """Construct a clean, deterministic `<=30` CJK-unit filename for chat-first outreach platform."""
    clean_ext = ext if ext.startswith(".") else f".{ext}"
    clean_name = ILLEGAL_FILENAME_CHARS_RE.sub("", candidate_name.strip()).replace(" ", "")
    clean_role = ILLEGAL_FILENAME_CHARS_RE.sub("", target_role.strip())
    clean_role = re.sub(r"[\s/\\|]+", "_", clean_role)
    clean_exp = ILLEGAL_FILENAME_CHARS_RE.sub("", experience_tag.strip()).replace(" ", "")

    parts = [p for p in (clean_name, clean_role, clean_exp) if p]
    stem = "-".join(parts) or "候选人-岗位简历"
    candidate_filename = f"{stem}{clean_ext}"

    if compute_cjk_equiv_length(candidate_filename) <= max_cjk_units and len(candidate_filename) <= 60:
        return candidate_filename

    # Trim role title gracefully until filename fits well inside the 30-unit ceiling
    ext_units = compute_cjk_equiv_length(clean_ext)
    fixed_parts = [p for p in (clean_name, clean_exp) if p]
    fixed_str = "-".join(fixed_parts)
    budget_for_role = max_cjk_units - ext_units - compute_cjk_equiv_length(fixed_str) - 1.5

    trimmed_role_chars: list[str] = []
    used = 0.0
    for ch in clean_role:
        w = 0.5 if ord(ch) < 128 else 1.0
        if used + w > max(3.0, budget_for_role):
            break
        trimmed_role_chars.append(ch)
        used += w

    trimmed_role = "".join(trimmed_role_chars).rstrip("_-")
    final_parts = [p for p in (clean_name, trimmed_role, clean_exp) if p]
    return f"{'-'.join(final_parts)}{clean_ext}"


def validate_short_filename(
    filename: str,
    allowed_extensions: tuple[str, ...] = (".pdf", ".png"),
    max_cjk_units: float = 30.0,
    max_raw_chars: int = 60,
) -> AuditReport:
    """Validate resume filename against chat-first outreach platform's silent upload truncation limits."""
    report = AuditReport(passed=True)
    raw_name = Path(filename).name
    cjk_units = compute_cjk_equiv_length(raw_name)
    raw_len = len(raw_name)
    report.metrics["filename"] = raw_name
    report.metrics["cjk_equiv_units"] = cjk_units
    report.metrics["raw_char_length"] = raw_len

    if not raw_name:
        report.add_error(
            "FILENAME_EMPTY",
            "filename",
            "Filename must not be empty.",
            repr(filename),
        )
        return report

    if filename != filename.strip():
        report.add_error(
            "FILENAME_WHITESPACE",
            "filename",
            "Filename has leading or trailing whitespace.",
            repr(filename),
        )

    if ILLEGAL_FILENAME_CHARS_RE.search(raw_name):
        report.add_error(
            "FILENAME_ILLEGAL_CHARS",
            "filename",
            "Filename contains illegal filesystem or uploader characters.",
            raw_name,
        )

    lower_name = raw_name.lower()
    if not any(lower_name.endswith(ext.lower()) for ext in allowed_extensions):
        report.add_error(
            "FILENAME_BAD_EXTENSION",
            "filename",
            f"Filename must end with one of {allowed_extensions}.",
            raw_name,
        )

    if cjk_units > max_cjk_units or raw_len > max_raw_chars:
        report.add_error(
            "FILENAME_TOO_LONG",
            "filename",
            (
                f"Filename weight ({cjk_units} CJK units / {raw_len} chars) exceeds chat-first outreach platform safe "
                f"limit (<={max_cjk_units} CJK units and <={max_raw_chars} chars; triggers silent upload rejection)."
            ),
            raw_name,
        )

    stem_lower = Path(raw_name).stem.lower()
    for token in UNPROFESSIONAL_FILENAME_TOKENS:
        if token in stem_lower:
            report.add_error(
                "FILENAME_UNPROFESSIONAL",
                "filename",
                f"Filename contains amateur draft marker '{token}'. Use '姓名-目标岗位-年限.pdf'.",
                raw_name,
            )
            break

    return report


def _contains_brand_token(text: str, token: str) -> bool:
    """Match ASCII brand tokens on word boundaries and CJK brand tokens by substring."""
    if not token or not text:
        return False
    if all(ord(c) < 128 for c in token):
        pattern = re.compile(rf"(?<![A-Za-z0-9_]){re.escape(token)}(?![A-Za-z0-9_])", re.IGNORECASE)
        return bool(pattern.search(text))
    return token in text


def load_brand_matrix(matrix_path: str | Path | None = None) -> dict[str, Any]:
    path = Path(matrix_path) if matrix_path is not None else DEFAULT_BRAND_MATRIX_PATH
    return json.loads(path.read_text(encoding="utf-8"))


def audit_competitor_brand_leaks(
    target_company: str,
    texts_to_check: dict[str, str],
    jd_text: str = "",
    allowlisted_terms: list[str] | None = None,
    matrix_path: str | Path | None = None,
) -> AuditReport:
    """Detect accidental cross-company competitor product/brand mentions."""
    report = AuditReport(passed=True)
    matrix = load_brand_matrix(matrix_path)
    ecosystems: list[dict[str, Any]] = matrix.get("ecosystems", [])
    allow_set = {t.strip().lower() for t in (allowlisted_terms or []) if t.strip()}

    # Identify which ecosystem(s) the target company belongs to
    target_eco_ids: set[str] = set()
    for eco in ecosystems:
        aliases = eco.get("company_aliases", []) + [eco.get("canonical_name", "")]
        if any(_contains_brand_token(target_company, alias) for alias in aliases if alias):
            target_eco_ids.add(str(eco["id"]))

    report.metrics["target_company"] = target_company
    report.metrics["matched_target_ecosystems"] = sorted(target_eco_ids)

    for field_name, content in texts_to_check.items():
        if not content:
            continue
        for eco in ecosystems:
            eco_id = str(eco["id"])
            if eco_id in target_eco_ids:
                continue

            # Check both exclusive product brands and canonical competitor company aliases
            tokens_to_scan = list(
                dict.fromkeys(
                    list(eco.get("exclusive_brands", [])) + list(eco.get("company_aliases", []))
                )
            )
            for brand in tokens_to_scan:
                if not brand or brand.lower() in allow_set:
                    continue
                if not _contains_brand_token(content, brand):
                    continue

                # Misattributing a competitor brand directly to target company ("贵司的抖音/扣子") is ALWAYS fatal
                misattribution_re = re.compile(
                    rf"(?:贵司|贵团队|贵部|你们)[^，。！？\n]{{0,10}}{re.escape(brand)}",
                    re.IGNORECASE,
                )
                if misattribution_re.search(content):
                    report.add_error(
                        "COMPETITOR_BRAND_MISATTRIBUTION",
                        field_name,
                        (
                            f"Fatal brand mix-up: attributed {eco['canonical_name']}'s brand "
                            f"'{brand}' to target company '{target_company}'."
                        ),
                        brand,
                    )
                    continue

                # If the target JD itself explicitly mentions an open-source model/tool (e.g., Qwen/DeepSeek),
                # referencing that exact term in alignment is allowed; otherwise block cross-company brand leak!
                if jd_text and _contains_brand_token(jd_text, brand):
                    continue

                report.add_error(
                    "COMPETITOR_BRAND_LEAK",
                    field_name,
                    (
                        f"Cross-company brand leak in '{field_name}': detected '{brand}' "
                        f"({eco['canonical_name']} ecosystem) while applying to '{target_company}'."
                    ),
                    brand,
                )

    return report


def audit_greeting_text(
    greeting_text: str,
    min_chars: int = 45,
    max_chars: int = 220,
    warn_duplicate_hello: bool = True,
) -> AuditReport:
    """Audit cold greeting message for length, placeholders, bot self-exposure, and platform-compliant rate safety."""
    report = AuditReport(passed=True)
    cleaned = (greeting_text or "").strip()
    char_len = len(cleaned)
    report.metrics["greeting_char_length"] = char_len

    if char_len < min_chars:
        report.add_error(
            "GREETING_TOO_SHORT",
            "greeting_text",
            f"Greeting is only {char_len} chars (< {min_chars}), resembling low-effort mass spam.",
            cleaned,
        )
    elif char_len > max_chars:
        report.add_error(
            "GREETING_TOO_LONG",
            "greeting_text",
            f"Greeting is {char_len} chars (> {max_chars}); mobile HR chat folds long walls of text.",
            cleaned[:80] + "...",
        )

    for pattern in UNFILLED_PLACEHOLDER_PATTERNS:
        match = pattern.search(cleaned)
        if match:
            report.add_error(
                "GREETING_UNFILLED_PLACEHOLDER",
                "greeting_text",
                f"Detected unfilled template placeholder '{match.group(0)}'.",
                match.group(0),
            )

    for code, pattern, msg in COLD_GREETING_DRAINAGE_PATTERNS:
        match = pattern.search(cleaned)
        if match:
            report.add_error(code, "greeting_text", msg, match.group(0))

    if warn_duplicate_hello and GENERIC_DUPLICATE_HELLO_RE.search(cleaned):
        report.add_warning(
            "WARN_DUPLICATE_HELLO_AFTER_AUTOGREET",
            "greeting_text",
            (
                "Clicking '立即沟通' on chat-first outreach platform already sends a preset '您好，...' bubble. "
                "Consider opening with a natural bridge like '针对贵司XX方向补充自荐：...' to avoid double '您好'."
            ),
            cleaned[:16],
        )

    return report


def audit_truthfulness_contract(
    master_profile: dict[str, Any],
    tailored_profile: dict[str, Any],
) -> AuditReport:
    """Verify immutable factual anchors (identity, schools, degrees, employers, dates) never mutated."""
    report = AuditReport(passed=True)

    master_basics = master_profile.get("basics", {})
    tailored_basics = tailored_profile.get("basics", {})
    for key in ("name", "phone", "email"):
        if master_basics.get(key) != tailored_basics.get(key):
            report.add_error(
                "TRUTHFULNESS_IDENTITY_MUTATION",
                f"basics.{key}",
                f"Immutable candidate field 'basics.{key}' was altered during tailoring.",
                f"{master_basics.get(key)!r} -> {tailored_basics.get(key)!r}",
            )

    master_edu = {
        (e.get("school", ""), e.get("degree", ""), e.get("major", ""), e.get("period", ""))
        for e in master_profile.get("education", [])
    }
    for idx, edu in enumerate(tailored_profile.get("education", [])):
        tup = (edu.get("school", ""), edu.get("degree", ""), edu.get("major", ""), edu.get("period", ""))
        if tup not in master_edu:
            report.add_error(
                "TRUTHFULNESS_EDUCATION_FABRICATION",
                f"education[{idx}]",
                "Tailored profile altered or fabricated an education record outside master vault.",
                str(tup),
            )

    master_exp_by_id = {
        str(exp.get("id", idx)): exp
        for idx, exp in enumerate(master_profile.get("experiences", []))
    }
    for idx, exp in enumerate(tailored_profile.get("experiences", [])):
        exp_id = str(exp.get("id", idx))
        if exp_id not in master_exp_by_id:
            report.add_error(
                "TRUTHFULNESS_EXPERIENCE_FABRICATION",
                f"experiences[{idx}]",
                f"Experience id '{exp_id}' does not exist in master candidate profile.",
                exp_id,
            )
            continue
        orig = master_exp_by_id[exp_id]
        for immutable_key in ("company", "period", "base_role"):
            if immutable_key in orig and orig.get(immutable_key) != exp.get(immutable_key):
                report.add_error(
                    "TRUTHFULNESS_EXPERIENCE_MUTATION",
                    f"experiences[{idx}].{immutable_key}",
                    f"Immutable experience fact '{immutable_key}' was mutated.",
                    f"{orig.get(immutable_key)!r} -> {exp.get(immutable_key)!r}",
                )

    return report


def audit_rendered_assets(
    pdf_path: str | Path,
    png_path: str | Path,
    min_png_width_px: int = 1900,
    max_png_size_mb: float = 10.0,
    max_pdf_size_mb: float = 10.0,
) -> AuditReport:
    """Verify rendered PDF is strictly 1 selectable A4 page and PNG is crisp 240-300+ DPI."""
    report = AuditReport(passed=True)
    pdf_file = Path(pdf_path)
    png_file = Path(png_path)

    fn_report = validate_short_filename(pdf_file.name, allowed_extensions=(".pdf",))
    for issue in fn_report.issues:
        report.issues.append(issue)
        if issue.severity == "ERROR":
            report.passed = False
    report.metrics.update({f"pdf_{k}": v for k, v in fn_report.metrics.items()})

    if not pdf_file.exists():
        report.add_error("PDF_MISSING", "pdf_path", f"PDF file does not exist: {pdf_file}")
        return report

    pdf_size_mb = round(pdf_file.stat().st_size / (1024 * 1024), 4)
    report.metrics["pdf_size_mb"] = pdf_size_mb
    if pdf_size_mb > max_pdf_size_mb:
        report.add_error(
            "PDF_FILE_TOO_LARGE",
            "pdf_path",
            f"PDF size {pdf_size_mb} MB exceeds chat-first outreach platform safe limit ({max_pdf_size_mb} MB).",
            f"{pdf_size_mb} MB",
        )

    with pymupdf.open(str(pdf_file)) as doc:
        page_count = doc.page_count
        report.metrics["pdf_page_count"] = page_count
        if page_count != 1:
            report.add_error(
                "SINGLE_PAGE_OVERFLOW",
                "pdf_path",
                f"Rendered resume has {page_count} pages; strictly 1 single A4 page is required.",
                f"page_count={page_count}",
            )
        extracted_text = doc[0].get_text().strip() if page_count >= 1 else ""
        report.metrics["pdf_extracted_chars"] = len(extracted_text)
        if len(extracted_text) < 80:
            report.add_error(
                "PDF_NOT_TEXT_SELECTABLE",
                "pdf_path",
                "Rendered PDF lacks sufficient selectable vector text for ATS parsing.",
                f"chars={len(extracted_text)}",
            )

    if not png_file.exists():
        report.add_error("PNG_MISSING", "png_path", f"PNG file does not exist: {png_file}")
        return report

    png_size_mb = round(png_file.stat().st_size / (1024 * 1024), 3)
    report.metrics["png_size_mb"] = png_size_mb
    if png_size_mb > max_png_size_mb:
        report.add_error(
            "PNG_FILE_TOO_LARGE",
            "png_path",
            f"PNG size {png_size_mb} MB exceeds platform chat upload limit ({max_png_size_mb} MB).",
            f"{png_size_mb} MB",
        )

    with PIL.Image.open(str(png_file)) as img:
        width, height = img.size
        report.metrics["png_width_px"] = width
        report.metrics["png_height_px"] = height
        if width < min_png_width_px:
            report.add_error(
                "PNG_RESOLUTION_TOO_LOW",
                "png_path",
                (
                    f"PNG width {width}px is below high-DPI legibility floor ({min_png_width_px}px; "
                    "300 DPI A4 = ~2480px wide)."
                ),
                f"{width}x{height}",
            )

    return report


def run_full_pre_send_audit(
    target_company: str,
    greeting_text: str,
    tailored_role_title: str,
    tailored_summary: str,
    jd_text: str = "",
    pdf_path: str | Path | None = None,
    png_path: str | Path | None = None,
    master_profile: dict[str, Any] | None = None,
    tailored_profile: dict[str, Any] | None = None,
    allowlisted_terms: list[str] | None = None,
    matrix_path: str | Path | None = None,
) -> AuditReport:
    """Execute all deterministic pre-send gates before opening a chat-first outreach platform chat."""
    combined = AuditReport(passed=True)

    sub_reports = [
        audit_greeting_text(greeting_text),
        audit_competitor_brand_leaks(
            target_company=target_company,
            texts_to_check={
                "greeting_text": greeting_text,
                "tailored_role_title": tailored_role_title,
                "tailored_summary": tailored_summary,
            },
            jd_text=jd_text,
            allowlisted_terms=allowlisted_terms,
            matrix_path=matrix_path,
        ),
    ]

    if master_profile is not None and tailored_profile is not None:
        sub_reports.append(audit_truthfulness_contract(master_profile, tailored_profile))

    if pdf_path is not None and png_path is not None:
        sub_reports.append(audit_rendered_assets(pdf_path=pdf_path, png_path=png_path))

    for sub in sub_reports:
        combined.metrics.update(sub.metrics)
        for issue in sub.issues:
            combined.issues.append(issue)
            if issue.severity == "ERROR":
                combined.passed = False

    return combined
