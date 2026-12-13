"""Single-page tailored PDF resume + 300 DPI mobile-ready PNG & Highlight Card renderer.

Key Capabilities:
1. Enforces Truthfulness Contract against `master_profile` before rendering.
2. Enforces chat-first outreach platform `<=30` CJK-unit short filename generation & validation.
3. Renders selectable-text vector single-page A4 PDF via PyMuPDF Story with automatic
   safe typography density fitting (`10.0pt` -> `9.3pt` -> `8.7pt`) and strict
   single-page overflow blocking (`SinglePageOverflowError` if > 1 page).
4. Renders 300 DPI Unsharp-Mask sharpened full-page PNG (~2480x3508px) AND an optional
   high-contrast mobile-first-screen Highlight Card PNG (1240px wide) so HR can scan
   fit in 3 seconds on mobile before unlocking PDF attachments.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import html
import io
import os
from pathlib import Path
import re
import shutil
import sys
from typing import Any

_REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

import PIL.Image
import PIL.ImageFilter
import pymupdf

from scripts.audit_guard import (
    audit_rendered_assets,
    audit_truthfulness_contract,
    suggest_safe_filename,
)


class SinglePageOverflowError(RuntimeError):
    """Raised when resume content exceeds one A4 page even at compact font tier."""


class TruthfulnessViolationError(ValueError):
    """Raised when tailored resume mutates immutable identity/education/employer facts."""


@dataclass
class RenderResult:
    """Paths and audit metrics produced by rendering a tailored resume bundle."""

    pdf_path: str
    png_path: str
    highlight_card_path: str
    pdf_filename: str
    png_filename: str
    page_count: int
    selected_font_pt: float
    png_dimensions: tuple[int, int]
    highlight_dimensions: tuple[int, int]
    font_source: str
    audit_passed: bool
    staged_png_path: str = ""
    staged_png_filename: str = ""
    audit_metrics: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def discover_cjk_font_pair() -> tuple[str | None, str | None, str | None]:
    """Locate clean cross-platform sans-serif CJK regular/bold fonts for PyMuPDF Archive."""
    candidates: list[tuple[str, str, str]] = []
    if sys.platform.startswith("win"):
        win_fonts = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
        candidates.extend(
            [
                (win_fonts, "Deng.ttf", "Dengb.ttf"),
                (win_fonts, "msyh.ttc", "msyhbd.ttc"),
                (win_fonts, "simhei.ttf", "simhei.ttf"),
            ]
        )
    elif sys.platform == "darwin":
        candidates.extend(
            [
                ("/System/Library/Fonts", "PingFang.ttc", "PingFang.ttc"),
                ("/System/Library/Fonts", "STHeiti Light.ttc", "STHeiti Medium.ttc"),
                ("/Library/Fonts", "Arial Unicode.ttf", "Arial Unicode.ttf"),
            ]
        )
    else:
        candidates.extend(
            [
                ("/usr/share/fonts/opentype/noto", "NotoSansCJK-Regular.ttc", "NotoSansCJK-Bold.ttc"),
                ("/usr/share/fonts/noto-cjk", "NotoSansCJK-Regular.ttc", "NotoSansCJK-Bold.ttc"),
                ("/usr/share/fonts/truetype/wqy", "wqy-zenhei.ttc", "wqy-zenhei.ttc"),
            ]
        )

    for folder, regular_name, bold_name in candidates:
        reg_path = Path(folder) / regular_name
        bold_path = Path(folder) / bold_name
        if reg_path.exists():
            return str(folder), regular_name, bold_name if bold_path.exists() else regular_name

    return None, None, None


def apply_tailor_spec(
    master_profile: dict[str, Any],
    tailor_spec: dict[str, Any],
) -> dict[str, Any]:
    """Create a tailored resume dictionary from master_profile without mutating immutable facts."""
    tailored = {
        "basics": dict(master_profile.get("basics", {})),
        "target_role": tailor_spec.get("target_role") or master_profile.get("default_target_role", ""),
        "summary": tailor_spec.get("tailored_summary") or master_profile.get("default_summary", ""),
        "skills": list(tailor_spec.get("ordered_skills") or master_profile.get("skills", [])),
        "education": [dict(e) for e in master_profile.get("education", [])],
        "experiences": [],
        "projects": [],
        "highlight_bullets": list(tailor_spec.get("highlight_bullets") or []),
        "jd_keywords": list(tailor_spec.get("jd_keywords") or []),
    }

    # Preserve exact immutable experience metadata while allowing bullet selection/ordering
    master_exps = {str(e.get("id", idx)): e for idx, e in enumerate(master_profile.get("experiences", []))}
    requested_exp_ids = tailor_spec.get("selected_experience_ids") or list(master_exps.keys())
    bullet_overrides: dict[str, list[str]] = tailor_spec.get("experience_bullets_override", {})

    for exp_id in requested_exp_ids:
        key = str(exp_id)
        if key not in master_exps:
            continue
        orig = dict(master_exps[key])
        if key in bullet_overrides and bullet_overrides[key]:
            # Only allow selecting/reordering from original bullets if enforce_subset=True
            orig_bullets = set(orig.get("bullets", []))
            chosen = [b for b in bullet_overrides[key] if b in orig_bullets]
            orig["bullets"] = chosen if chosen else list(orig.get("bullets", []))
        tailored["experiences"].append(orig)

    master_projs = {str(p.get("id", idx)): p for idx, p in enumerate(master_profile.get("projects", []))}
    requested_proj_ids = tailor_spec.get("selected_project_ids") or list(master_projs.keys())
    for proj_id in requested_proj_ids:
        key = str(proj_id)
        if key in master_projs:
            tailored["projects"].append(dict(master_projs[key]))

    truth_report = audit_truthfulness_contract(master_profile, tailored)
    if not truth_report.passed:
        reasons = "; ".join(i.message for i in truth_report.issues)
        raise TruthfulnessViolationError(f"Truthfulness contract violation: {reasons}")

    return tailored


def _build_resume_html_and_css(
    profile: dict[str, Any],
    base_font_pt: float,
    regular_font: str | None,
    bold_font: str | None,
) -> tuple[str, str]:
    font_face_css = ""
    font_family = "sans-serif"
    if regular_font:
        font_face_css = (
            f"@font-face {{ font-family: 'ResumeSans'; src: url('{regular_font}'); font-weight: 400; }}\n"
            f"@font-face {{ font-family: 'ResumeSans'; src: url('{bold_font or regular_font}'); font-weight: 700; }}\n"
        )
        font_family = "'ResumeSans', sans-serif"

    line_height = 1.38 if base_font_pt >= 9.5 else 1.32
    section_gap = 7 if base_font_pt >= 9.5 else 5
    item_gap = 4 if base_font_pt >= 9.5 else 3

    css = f"""
    {font_face_css}
    body {{
        font-family: {font_family};
        font-size: {base_font_pt}pt;
        line-height: {line_height};
        color: #1e293b;
        margin: 0;
        padding: 0;
    }}
    .header {{
        border-bottom: 1.5pt solid #0f172a;
        padding-bottom: 6pt;
        margin-bottom: {section_gap}pt;
    }}
    .name-row {{
        font-size: {base_font_pt + 7.5:.1f}pt;
        font-weight: 700;
        color: #0f172a;
        margin: 0 0 2pt 0;
    }}
    .target-role {{
        font-size: {base_font_pt + 1.5:.1f}pt;
        font-weight: 700;
        color: #1d4ed8;
        margin: 0 0 3pt 0;
    }}
    .contact-line {{
        font-size: {max(8.0, base_font_pt - 0.8):.1f}pt;
        color: #475569;
        margin: 0;
    }}
    .section-title {{
        font-size: {base_font_pt + 1.2:.1f}pt;
        font-weight: 700;
        color: #0f172a;
        background-color: #f1f5f9;
        border-left: 3pt solid #1d4ed8;
        padding: 2pt 6pt;
        margin: {section_gap}pt 0 4pt 0;
    }}
    .summary {{
        margin: 0 0 3pt 0;
        color: #334155;
    }}
    .skills-line {{
        margin: 0 0 2pt 0;
        color: #1e293b;
    }}
    .entry {{
        margin-bottom: {item_gap}pt;
    }}
    .entry-head {{
        font-weight: 700;
        color: #0f172a;
        margin: 0 0 1.5pt 0;
    }}
    .entry-sub {{
        color: #475569;
        font-weight: 400;
    }}
    ul {{
        margin: 1pt 0 2pt 0;
        padding-left: 14pt;
    }}
    li {{
        margin-bottom: 1.5pt;
    }}
    """

    basics = profile.get("basics", {})
    name = html.escape(str(basics.get("name", "候选人")))
    target_role = html.escape(str(profile.get("target_role", "")))
    contact_parts = [
        basics.get("phone", ""),
        basics.get("email", ""),
        basics.get("city", ""),
        basics.get("experience_years", ""),
        basics.get("github", ""),
    ]
    contact_str = "  |  ".join(html.escape(str(p)) for p in contact_parts if p)

    parts = [
        "<html><body>",
        "<div class='header'>",
        f"<p class='name-row'>{name}</p>",
        f"<p class='target-role'>求职意向：{target_role}</p>" if target_role else "",
        f"<p class='contact-line'>{contact_str}</p>",
        "</div>",
    ]

    summary = str(profile.get("summary", "")).strip()
    if summary:
        parts.append("<div class='section-title'>个人优势与岗位匹配</div>")
        parts.append(f"<p class='summary'>{html.escape(summary)}</p>")

    skills = [str(s).strip() for s in profile.get("skills", []) if str(s).strip()]
    if skills:
        parts.append("<div class='section-title'>核心技术栈</div>")
        parts.append(f"<p class='skills-line'>{' · '.join(html.escape(s) for s in skills)}</p>")

    experiences = profile.get("experiences", [])
    if experiences:
        parts.append("<div class='section-title'>工作与实习经历</div>")
        for exp in experiences:
            co = html.escape(str(exp.get("company", "")))
            role = html.escape(str(exp.get("base_role", "")))
            period = html.escape(str(exp.get("period", "")))
            parts.append("<div class='entry'>")
            parts.append(
                f"<p class='entry-head'>{co} — {role} <span class='entry-sub'>({period})</span></p>"
            )
            bullets = [str(b).strip() for b in exp.get("bullets", []) if str(b).strip()]
            if bullets:
                parts.append("<ul>")
                for b in bullets:
                    parts.append(f"<li>{html.escape(b)}</li>")
                parts.append("</ul>")
            parts.append("</div>")

    projects = profile.get("projects", [])
    if projects:
        parts.append("<div class='section-title'>核心项目代表作</div>")
        for proj in projects:
            pname = html.escape(str(proj.get("name", "")))
            prole = html.escape(str(proj.get("role", "")))
            pperiod = html.escape(str(proj.get("period", "")))
            stack = html.escape(str(proj.get("tech_stack", "")))
            meta = " · ".join(x for x in (prole, stack, pperiod) if x)
            parts.append("<div class='entry'>")
            parts.append(
                f"<p class='entry-head'>{pname} <span class='entry-sub'>({meta})</span></p>"
                if meta
                else f"<p class='entry-head'>{pname}</p>"
            )
            bullets = [str(b).strip() for b in proj.get("bullets", []) if str(b).strip()]
            if bullets:
                parts.append("<ul>")
                for b in bullets:
                    parts.append(f"<li>{html.escape(b)}</li>")
                parts.append("</ul>")
            parts.append("</div>")

    education = profile.get("education", [])
    if education:
        parts.append("<div class='section-title'>教育背景</div>")
        for edu in education:
            school = html.escape(str(edu.get("school", "")))
            degree = html.escape(str(edu.get("degree", "")))
            major = html.escape(str(edu.get("major", "")))
            period = html.escape(str(edu.get("period", "")))
            honors = html.escape(str(edu.get("honors", "")))
            line = " · ".join(x for x in (school, degree, major, period, honors) if x)
            parts.append(f"<p class='entry-head'>{line}</p>")

    parts.append("</body></html>")
    return "\n".join(parts), css


def _compile_pdf_bytes(
    html_body: str,
    user_css: str,
    font_dir: str | None,
) -> tuple[bytes, int]:
    archive = pymupdf.Archive(font_dir) if font_dir else None
    story = pymupdf.Story(html=html_body, user_css=user_css, archive=archive)
    buf = io.BytesIO()
    writer = pymupdf.DocumentWriter(buf)
    mediabox = pymupdf.paper_rect("a4")
    where = mediabox + (34, 30, -34, -30)

    more = 1
    pages = 0
    while more and pages < 5:
        dev = writer.begin_page(mediabox)
        more, _ = story.place(where)
        story.draw(dev)
        writer.end_page()
        pages += 1
    writer.close()

    pdf_bytes = buf.getvalue()
    with pymupdf.open("pdf", pdf_bytes) as doc:
        pages_count = doc.page_count
        doc.subset_fonts()
        compact_bytes = doc.tobytes(garbage=4, deflate=True)
        return compact_bytes, pages_count


def _render_pdf_to_sharpened_png(
    pdf_path: Path,
    png_path: Path,
    dpi: int = 300,
) -> tuple[int, int]:
    """Render single-page PDF to 300 DPI RGB PNG with gentle unsharp-mask text crispness."""
    with pymupdf.open(str(pdf_path)) as doc:
        page = doc[0]
        pix = page.get_pixmap(dpi=dpi, alpha=False)
        img = PIL.Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
        sharpened = img.filter(PIL.ImageFilter.UnsharpMask(radius=0.8, percent=115, threshold=2))
        sharpened.save(str(png_path), format="PNG", optimize=True)
        return sharpened.size


def _render_mobile_highlight_card(
    profile: dict[str, Any],
    target_company: str,
    output_png_path: Path,
    font_dir: str | None,
    regular_font: str | None,
    bold_font: str | None,
) -> tuple[int, int]:
    """Render a large-font mobile-first highlight card (~1240px wide) for instant HR scanning."""
    font_face_css = ""
    font_family = "sans-serif"
    if regular_font:
        font_face_css = (
            f"@font-face {{ font-family: 'CardSans'; src: url('{regular_font}'); font-weight: 400; }}\n"
            f"@font-face {{ font-family: 'CardSans'; src: url('{bold_font or regular_font}'); font-weight: 700; }}\n"
        )
        font_family = "'CardSans', sans-serif"

    basics = profile.get("basics", {})
    name = html.escape(str(basics.get("name", "候选人")))
    exp_years = html.escape(str(basics.get("experience_years", "")))
    city = html.escape(str(basics.get("city", "")))
    target_role = html.escape(str(profile.get("target_role", "")))
    co_label = html.escape(target_company.strip()) if target_company.strip() else "目标团队"

    bullets = [str(b).strip() for b in profile.get("highlight_bullets", []) if str(b).strip()]
    if not bullets:
        for exp in profile.get("experiences", []):
            for b in exp.get("bullets", []):
                if len(bullets) < 3:
                    bullets.append(str(b))
    bullets = bullets[:4]

    edu_line = ""
    if profile.get("education"):
        e0 = profile["education"][0]
        edu_line = " · ".join(
            html.escape(str(x))
            for x in (e0.get("school", ""), e0.get("degree", ""), e0.get("major", ""))
            if x
        )

    skills = [html.escape(str(s)) for s in profile.get("skills", [])[:8]]
    skill_line = "  ·  ".join(skills)

    css = f"""
    {font_face_css}
    body {{
        font-family: {font_family};
        background-color: #f8fafc;
        color: #0f172a;
        margin: 0;
        padding: 0;
    }}
    .banner {{
        background-color: #0f172a;
        color: #ffffff;
        padding: 16pt 18pt;
        margin-bottom: 12pt;
    }}
    .badge {{
        font-size: 9.5pt;
        color: #93c5fd;
        font-weight: 700;
        margin: 0 0 4pt 0;
    }}
    .title {{
        font-size: 18pt;
        font-weight: 700;
        color: #ffffff;
        margin: 0 0 4pt 0;
    }}
    .sub {{
        font-size: 11pt;
        color: #cbd5e1;
        margin: 0;
    }}
    .card {{
        background-color: #ffffff;
        border: 1pt solid #e2e8f0;
        padding: 10pt 14pt;
        margin: 0 12pt 10pt 12pt;
    }}
    .card-title {{
        font-size: 12pt;
        font-weight: 700;
        color: #1d4ed8;
        margin: 0 0 6pt 0;
    }}
    li {{
        font-size: 11pt;
        line-height: 1.45;
        margin-bottom: 5pt;
        color: #1e293b;
    }}
    .skills {{
        font-size: 10.5pt;
        line-height: 1.45;
        color: #334155;
        margin: 0;
    }}
    .footer {{
        font-size: 9.5pt;
        color: #475569;
        padding: 4pt 14pt 0 14pt;
    }}
    """

    bullet_items = "\n".join(f"<li>{html.escape(b)}</li>" for b in bullets)
    card_html = f"""
    <html><body>
      <div class="banner">
        <p class="badge">精准岗位概览卡 · 致 {co_label} 招聘团队</p>
        <p class="title">{name}｜应聘 {target_role}</p>
        <p class="sub">{' · '.join(x for x in (exp_years, city, edu_line) if x)}</p>
      </div>
      <div class="card">
        <p class="card-title">核心成果与岗位匹配亮点</p>
        <ul>{bullet_items}</ul>
      </div>
      <div class="card">
        <p class="card-title">核心技术栈</p>
        <p class="skills">{skill_line}</p>
      </div>
      <p class="footer">注：因平台回复前暂锁 PDF 附件，先附核心概览供查阅；收到回复后将第一时间奉上完整单页 PDF 简历与作品集。</p>
    </body></html>
    """

    archive = pymupdf.Archive(font_dir) if font_dir else None
    story = pymupdf.Story(html=card_html, user_css=css, archive=archive)
    buf = io.BytesIO()
    writer = pymupdf.DocumentWriter(buf)
    # Mobile-friendly ~3:4 portrait card (413pt wide -> at 216 DPI = ~1240px wide)
    mediabox = pymupdf.Rect(0, 0, 413, 620)
    dev = writer.begin_page(mediabox)
    _, filled = story.place(mediabox + (8, 8, -8, -8))
    story.draw(dev)
    writer.end_page()
    writer.close()

    with pymupdf.open("pdf", buf.getvalue()) as doc:
        page = doc[0]
        content_bottom = float(filled[3]) if len(filled) >= 4 else 520.0
        tight_height = min(620.0, max(300.0, content_bottom + 22.0))
        page.set_cropbox(pymupdf.Rect(0, 0, 413, tight_height))
        pix = page.get_pixmap(dpi=216, alpha=False)
        img = PIL.Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
        sharpened = img.filter(PIL.ImageFilter.UnsharpMask(radius=0.7, percent=110, threshold=2))
        sharpened.save(str(output_png_path), format="PNG", optimize=True)
        return sharpened.size


def render_tailored_resume_bundle(
    master_profile: dict[str, Any],
    tailor_spec: dict[str, Any],
    output_dir: str | Path,
    dpi: int = 300,
    stage_dir: str | Path | None = None,
    stage_slug: str = "",
) -> RenderResult:
    """Render compliant single-page PDF, 300 DPI full-page PNG, and mobile highlight card."""
    tailored = apply_tailor_spec(master_profile, tailor_spec)
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    basics = tailored.get("basics", {})
    candidate_name = str(basics.get("name", "候选人"))
    target_role = str(tailored.get("target_role", "工程师"))
    exp_tag = str(basics.get("experience_short", basics.get("experience_years", "")))
    target_company = str(tailor_spec.get("target_company", ""))

    pdf_filename = suggest_safe_filename(candidate_name, target_role, exp_tag, ext=".pdf")
    png_filename = Path(pdf_filename).with_suffix(".png").name
    card_filename = suggest_safe_filename(candidate_name, target_role, "亮点卡", ext=".png")

    pdf_path = out_dir / pdf_filename
    png_path = out_dir / png_filename
    card_path = out_dir / card_filename

    font_dir, reg_font, bold_font = discover_cjk_font_pair()

    chosen_pdf_bytes: bytes | None = None
    chosen_font_pt = 10.0
    final_pages = 0

    for font_pt in (10.0, 9.4, 8.8, 8.3):
        html_body, css = _build_resume_html_and_css(tailored, font_pt, reg_font, bold_font)
        pdf_bytes, pages = _compile_pdf_bytes(html_body, css, font_dir)
        final_pages = pages
        if pages == 1:
            chosen_pdf_bytes = pdf_bytes
            chosen_font_pt = font_pt
            break

    if chosen_pdf_bytes is None:
        raise SinglePageOverflowError(
            f"Resume content overflowed to {final_pages} pages even at 8.3pt compact tier. "
            "Trim bullet count or wording in tailor_spec before retrying."
        )

    pdf_path.write_bytes(chosen_pdf_bytes)
    png_dims = _render_pdf_to_sharpened_png(pdf_path, png_path, dpi=max(240, dpi))
    card_dims = _render_mobile_highlight_card(
        tailored, target_company, card_path, font_dir, reg_font, bold_font
    )

    staged_png_path = ""
    staged_png_filename = ""
    if stage_dir is not None:
        s_dir = Path(stage_dir)
        s_dir.mkdir(parents=True, exist_ok=True)
        clean_slug = re.sub(r"[^A-Za-z0-9_]+", "_", stage_slug.strip()).strip("_").lower() or "current"
        staged_png_filename = f"resume_{clean_slug}_300dpi.png"
        dest = s_dir / staged_png_filename
        shutil.copy2(png_path, dest)
        staged_png_path = str(dest)

    asset_audit = audit_rendered_assets(pdf_path=pdf_path, png_path=png_path)
    return RenderResult(
        pdf_path=str(pdf_path),
        png_path=str(png_path),
        highlight_card_path=str(card_path),
        pdf_filename=pdf_filename,
        png_filename=png_filename,
        page_count=1,
        selected_font_pt=chosen_font_pt,
        png_dimensions=png_dims,
        highlight_dimensions=card_dims,
        font_source=reg_font or "pymupdf-builtin-cjk",
        audit_passed=asset_audit.passed,
        staged_png_path=staged_png_path,
        staged_png_filename=staged_png_filename,
        audit_metrics=asset_audit.metrics,
    )
