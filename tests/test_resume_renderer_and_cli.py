"""End-to-end tests for 1-page PDF + 300 DPI PNG rendering, CLI commands, and zero-PII scan."""

from __future__ import annotations

import copy
import json
from pathlib import Path
import subprocess
import sys

import PIL.Image
import pymupdf
import pytest

from scripts import outreach_cli
from scripts.audit_guard import run_full_pre_send_audit
from scripts.resume_renderer import SinglePageOverflowError, render_tailored_resume_bundle

ROOT_DIR = Path(__file__).resolve().parent.parent
EXAMPLES_DIR = ROOT_DIR / "examples"


def test_render_single_page_pdf_300dpi_png_and_highlight_card(tmp_path: Path) -> None:
    master = json.loads((EXAMPLES_DIR / "master_profile.example.json").read_text(encoding="utf-8"))
    tailor = json.loads((EXAMPLES_DIR / "tailor_spec.example.json").read_text(encoding="utf-8"))

    result = render_tailored_resume_bundle(
        master_profile=master,
        tailor_spec=tailor,
        output_dir=tmp_path,
        dpi=300,
    )
    assert result.page_count == 1
    assert result.audit_passed is True

    pdf_file = Path(result.pdf_path)
    png_file = Path(result.png_path)
    card_file = Path(result.highlight_card_path)
    assert pdf_file.exists()
    assert pdf_file.stat().st_size < 1_000_000  # Subsetted CJK fonts keep PDF < 1 MB
    assert png_file.exists()
    assert card_file.exists()

    with pymupdf.open(str(pdf_file)) as doc:
        assert doc.page_count == 1
        text = doc[0].get_text().replace("\xa0", " ")
        assert "张明" in text
        assert "AI Agent" in text

    with PIL.Image.open(str(png_file)) as img:
        w, h = img.size
        assert w >= 2400
        assert h > w  # Portrait A4

    with PIL.Image.open(str(card_file)) as card_img:
        cw, ch = card_img.size
        assert cw >= 1200
        assert ch >= 900

    full_audit = run_full_pre_send_audit(
        target_company=tailor["target_company"],
        greeting_text=tailor["greeting_text"],
        tailored_role_title=tailor["target_role"],
        tailored_summary=tailor["tailored_summary"],
        jd_text="负责 Multi-Agent 与 RAG 优化",
        pdf_path=pdf_file,
        png_path=png_file,
        master_profile=master,
    )
    assert full_audit.passed is True


def test_single_page_overflow_raises_error(tmp_path: Path) -> None:
    master = json.loads((EXAMPLES_DIR / "master_profile.example.json").read_text(encoding="utf-8"))
    tailor = json.loads((EXAMPLES_DIR / "tailor_spec.example.json").read_text(encoding="utf-8"))

    # Artificially inflate master profile with 14 long experiences to force >1 page overflow
    bloated = copy.deepcopy(master)
    base_exp = copy.deepcopy(bloated["experiences"][0])
    bloated["experiences"] = []
    for idx in range(14):
        item = copy.deepcopy(base_exp)
        item["id"] = f"exp_extra_{idx}"
        item["company"] = f"星海智算第{idx}事业部有限公司"
        item["bullets"] = [
            f"第{idx}段超长经历描述：主导超大规模多智能体协作、向量检索引擎重构、低时延推理网关及自动化回归评测基础设施建设，全面提升稳定性与吞吐量。"
            for _ in range(3)
        ]
        bloated["experiences"].append(item)
    tailor["selected_experience_ids"] = [e["id"] for e in bloated["experiences"]]

    with pytest.raises(SinglePageOverflowError):
        render_tailored_resume_bundle(bloated, tailor, tmp_path, dpi=240)


def _make_timezone_neutral_prefs(tmp_path: Path) -> Path:
    prefs = json.loads((EXAMPLES_DIR / "preferences.example.json").read_text(encoding="utf-8"))
    prefs.setdefault("pacing", {})["enforce_active_hours"] = False
    out = tmp_path / "preferences.ci.json"
    out.write_text(json.dumps(prefs, ensure_ascii=False), encoding="utf-8")
    return out


def test_cli_end_to_end_smoke_and_zero_pii(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    state_path = tmp_path / "pacing_state.json"
    out_dir = tmp_path / "rendered"
    prefs_path = _make_timezone_neutral_prefs(tmp_path)

    assert outreach_cli.main(["preflight", "--state", str(state_path), "--config", str(prefs_path)]) == 0
    _ = capsys.readouterr()

    assert outreach_cli.main(["score-jd", "--prefs", str(prefs_path), "--job", str(EXAMPLES_DIR / "sample_job.example.json")]) == 0
    score_payload = json.loads(capsys.readouterr().out)
    assert score_payload["passed_threshold"] is True

    assert outreach_cli.main(["plan-pace", "--state", str(state_path), "--score", str(score_payload["match_score"]), "--jd-chars", "520"]) == 0
    pace_payload = json.loads(capsys.readouterr().out)
    assert pace_payload["allowed_to_apply"] is True
    assert pace_payload["reading_dwell_sec"] >= 9.0

    assert outreach_cli.main(["render-resume", "--master", str(EXAMPLES_DIR / "master_profile.example.json"), "--tailor", str(EXAMPLES_DIR / "tailor_spec.example.json"), "--out-dir", str(out_dir)]) == 0
    render_payload = json.loads(capsys.readouterr().out)
    assert render_payload["page_count"] == 1

    assert outreach_cli.main([
        "audit-send",
        "--tailor", str(EXAMPLES_DIR / "tailor_spec.example.json"),
        "--master", str(EXAMPLES_DIR / "master_profile.example.json"),
        "--pdf", render_payload["pdf_path"],
        "--png", render_payload["png_path"],
    ]) == 0
    audit_payload = json.loads(capsys.readouterr().out)
    assert audit_payload["passed"] is True

    assert outreach_cli.main(["pii-scan", "--root", str(ROOT_DIR)]) == 0
    pii_payload = json.loads(capsys.readouterr().out)
    assert pii_payload["passed"] is True
    assert pii_payload["finding_count"] == 0


def test_direct_script_execution_via_subprocess() -> None:
    proc = subprocess.run(
        [sys.executable, "scripts/outreach_cli.py", "validate-filename", "张明-AI_Agent工程师-3年.pdf"],
        cwd=str(ROOT_DIR),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert proc.returncode == 0
    payload = json.loads(proc.stdout)
    assert payload["passed"] is True


def test_prepare_wave_batch_pipeline_and_staging(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    good_job = json.loads((EXAMPLES_DIR / "sample_job.example.json").read_text(encoding="utf-8"))
    good_tailor = json.loads((EXAMPLES_DIR / "tailor_spec.example.json").read_text(encoding="utf-8"))

    bad_bot_job = copy.deepcopy(good_job)
    bad_bot_job["job_id"] = "role_demo_bot_leak"
    bad_bot_job["company"] = "另一家智能科技公司"
    bad_bot_tailor = copy.deepcopy(good_tailor)
    bad_bot_tailor["target_company"] = "另一家智能科技公司"
    bad_bot_tailor["greeting_text"] = "针对贵司岗位补充自荐：我有3年经验，您回复后系统将自动发送完整PDF简历给您！"

    low_job = {
        "job_id": "role_demo_annotation",
        "company": "某传媒公司",
        "job_title": "大模型数据标注实习生",
        "city": "上海",
        "salary_text": "150-200元/天",
        "jd_text": "负责日常大模型文本数据标注与清洗。",
    }

    manifest_path = tmp_path / "wave_manifest.json"
    manifest_path.write_text(
        json.dumps(
            {
                "items": [
                    {"slug": "good_01", "job": good_job, "tailor": good_tailor},
                    {"slug": "bot_leak_02", "job": bad_bot_job, "tailor": bad_bot_tailor},
                    {"slug": "skip_ann_03", "job": low_job, "tailor": good_tailor},
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    stage_dir = tmp_path / "uploads"
    prefs_path = _make_timezone_neutral_prefs(tmp_path)
    rc = outreach_cli.main(
        [
            "prepare-wave",
            "--manifest", str(manifest_path),
            "--master", str(EXAMPLES_DIR / "master_profile.example.json"),
            "--config", str(prefs_path),
            "--state", str(tmp_path / "state.json"),
            "--db", str(tmp_path / "ledger.sqlite"),
            "--out-dir", str(tmp_path / "resumes"),
            "--stage-dir", str(stage_dir),
        ]
    )
    assert rc == 0
    wave_out = json.loads(capsys.readouterr().out)
    assert wave_out["wave_ready"] is True
    assert wave_out["ready_to_send_count"] == 1

    actions = {item["slug"]: item["action"] for item in wave_out["items"]}
    assert actions["good_01"] == "READY_TO_SEND"
    assert actions["bot_leak_02"] == "BLOCKED_AUDIT_FAILURE"
    assert actions["skip_ann_03"] == "SKIP_LOW_MATCH"

    staged_file = stage_dir / "resume_good_01_300dpi.png"
    assert staged_file.exists()


def test_zero_platform_specific_branding_in_public_repo() -> None:
    """Guarantee public repository stays platform-neutral and free of sensitive spam/ban terminology."""
    forbidden_tokens = ("zhipin", "boss_cli", "直聘", "海投", "封号", "养号")
    skip_dirs = {".git", ".venv", "__pycache__", ".pytest_cache", "runtime", "output"}
    violations: list[str] = []

    for path in ROOT_DIR.rglob("*"):
        if not path.is_file() or any(part in skip_dirs for part in path.parts):
            continue
        if path.name == "test_resume_renderer_and_cli.py":
            continue
        if path.suffix.lower() in {".png", ".jpg", ".jpeg", ".pdf", ".sqlite", ".db", ".lock"}:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        lower_text = text.lower()
        for tok in forbidden_tokens:
            if tok in lower_text:
                rel = str(path.relative_to(ROOT_DIR)).replace("\\", "/")
                violations.append(f"{rel}: contains '{tok}'")

    assert violations == []

