from __future__ import annotations

import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import render_canvas  # noqa: E402
from render_canvas import CanvasValidationError, parse_findings_markdown, render_canvas_html, validate_bundle  # noqa: E402

DEMO_DIR = ROOT / "runs" / "demo_calr_mf"


class TestRenderCanvasGates(unittest.TestCase):
    def setUp(self) -> None:
        self.canvas = json.loads((DEMO_DIR / "canvas_data.json").read_text(encoding="utf-8"))
        self.findings_md = (DEMO_DIR / "findings.md").read_text(encoding="utf-8")
        self.findings = parse_findings_markdown(self.findings_md)

    def test_demo_bundle_passes_all_gates_and_renders_self_contained_html(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_html = Path(tmp) / "out_canvas.html"
            res = render_canvas_html(
                canvas_path=DEMO_DIR / "canvas_data.json",
                findings_path=DEMO_DIR / "findings.md",
                out_path=out_html,
            )
            self.assertEqual(res["status"], "valid")
            self.assertEqual(res["coverage_slots_checked"], 9)
            html_text = out_html.read_text(encoding="utf-8")
            self.assertIn("突变 CALR（mutCALR）靶向疗法", html_text)
            self.assertNotIn("__TARGETGATE_PAYLOAD__", html_text)
            # 确保单文件离线无外部 CDN 脚本依赖
            self.assertNotIn("https://cdn.", html_text)
            self.assertNotIn("<script src=", html_text)

    def test_missing_coverage_slot_is_rejected(self) -> None:
        bad = copy.deepcopy(self.canvas)
        del bad["source_coverage"]["china_cde_trials"]
        with self.assertRaises(CanvasValidationError) as ctx:
            validate_bundle(bad, self.findings)
        self.assertIn("china_cde_trials", str(ctx.exception))

    def test_secondary_source_without_note_or_missing_url_is_rejected(self) -> None:
        bad_findings = copy.deepcopy(self.findings)
        bad_findings["F14"]["secondary_note"] = ""
        bad_findings["F1"]["url"] = "ftp://invalid-link"
        with self.assertRaises(CanvasValidationError) as ctx:
            validate_bundle(self.canvas, bad_findings)
        msg = str(ctx.exception)
        self.assertIn("secondary_note", msg)
        self.assertIn("缺少合法的 http(s) URL", msg)

    def test_non_head_to_head_without_warning_is_rejected(self) -> None:
        bad = copy.deepcopy(self.canvas)
        bad["clinical_comparisons"][0]["is_head_to_head"] = False
        bad["clinical_comparisons"][0]["incomparability_warning"] = ""
        with self.assertRaises(CanvasValidationError) as ctx:
            validate_bundle(bad, self.findings)
        self.assertIn("incomparability_warning", str(ctx.exception))

    def test_missing_kill_criteria_or_t_launch_flow_is_rejected(self) -> None:
        bad = copy.deepcopy(self.canvas)
        bad["decision"]["kill_criteria"] = bad["decision"]["kill_criteria"][:1]
        bad["patient_flow"]["t_launch_year"] = 2026
        with self.assertRaises(CanvasValidationError) as ctx:
            validate_bundle(bad, self.findings)
        msg = str(ctx.exception)
        self.assertIn("kill_criteria", msg)
        self.assertIn("t_launch_year > t0_year", msg)

    def test_dangling_finding_id_is_rejected(self) -> None:
        bad = copy.deepcopy(self.canvas)
        bad["decision"]["finding_ids"].append("F999")
        with self.assertRaises(CanvasValidationError) as ctx:
            validate_bundle(bad, self.findings)
        self.assertIn("[F999]", str(ctx.exception))

    def test_empty_graveyard_requires_search_proof_explanation(self) -> None:
        bad = copy.deepcopy(self.canvas)
        bad["graveyard"] = {"confirmed_zero_explanation": "无", "items": []}
        with self.assertRaises(CanvasValidationError) as ctx:
            validate_bundle(bad, self.findings)
        self.assertIn("confirmed_zero_explanation", str(ctx.exception))

    def test_safe_inline_json_escapes_closing_script_tag(self) -> None:
        escaped = render_canvas.safe_inline_json({"danger": "</script><script>alert(1)</script>"})
        self.assertNotIn("</script>", escaped)
        self.assertIn("<\\/script>", escaped)


if __name__ == "__main__":
    unittest.main()
