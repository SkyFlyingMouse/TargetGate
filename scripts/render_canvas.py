#!/usr/bin/env python3
"""TargetGate 反自欺硬门禁校验与单文件交互式立项沙盘画布生成器（零第三方依赖）。

为什么需要这个脚本：
光靠 Prompt 叮嘱 AI「不要报喜不报忧、不要跨试验裸比、不要漏查国内管线」，AI 一写嗨就会忘。
本脚本把立项规矩变成确定性代码门禁——少查一格信源、少标一个非头对头警示、少写一条枪毙标准、
或者引用了 findings.md 里不存在/没挂 URL 的证据，直接抛 ValidationError 拒绝出图。

用法:
  python3 scripts/render_canvas.py \
    --data runs/demo_calr_mf/canvas_data.json \
    --findings runs/demo_calr_mf/findings.md \
    --out runs/demo_calr_mf/demo_calr_mf_canvas.html
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
DEFAULT_TEMPLATE = HERE.parent / "templates" / "canvas.html"

REQUIRED_COVERAGE_SLOTS: dict[str, str] = {
    "target_biology_safety": "① 靶点机制、遗传学与在靶毒性",
    "molecule_code_dict": "② 全分子研发代号词典（OT + NCIt + ChEMBL）",
    "global_trials_ctgov": "③ 全球 CT.gov 临床管线",
    "china_cde_trials": "④ 中国 CDE 临床登记与受理号",
    "cross_moa_indication_competitors": "⑤ 同适应症跨机制 II/III 期对手",
    "graveyard_and_crl": "⑥ 失败坟场（whyStopped）与 FDA CRL",
    "clinical_guidelines_soc": "⑦ 中欧美临床指南与现行 SoC",
    "bd_deals_and_sales": "⑧ 近 3 年 BD 交易首付条款与标杆药年报销售额",
    "patents_and_reconciliation": "⑨ 核心专利同族与招股书/10-K/ByDrug 交叉对账",
}

VALID_COVERAGE_STATUS = {"verified", "confirmed_empty", "dead_end"}
VALID_EVIDENCE_TIERS = {"approved_fact", "clinical_trial", "hypothesis"}
VALID_SOURCE_LEVELS = {"primary", "secondary"}
VALID_STRENGTHS = {"strong", "medium", "weak"}
VALID_VERDICTS = {"GO", "CONDITIONAL_GO", "NO_GO"}
REQUIRED_STAKEHOLDERS = {"clinician", "patient", "payer", "pharma_bd"}
REQUIRED_INDICATION_SCORES = {
    "commercial_validation",
    "soc_hard_gap",
    "stratification_clarity",
    "multi_moa_fit",
    "indication_expansion",
}

FINDING_HEADING_RE = re.compile(r"^###\s+\[(F\d+)\]\s+(.+?)\s*$")
FINDING_FIELD_RE = re.compile(r"^-\s*([a-z_]+)\s*:\s*(.+?)\s*$")


class CanvasValidationError(ValueError):
    """反自欺或完备性硬校验未通过时抛出，汇总全部违规项一次性报出。"""

    def __init__(self, errors: list[str]) -> None:
        self.errors = errors
        joined = "\n  - ".join(errors)
        super().__init__(f"立项画布反自欺硬门禁未通过（共 {len(errors)} 项违规）：\n  - {joined}")


def parse_findings_markdown(md_text: str) -> dict[str, dict[str, str]]:
    """解析 findings.md 中的结构化证据块（### [F1] 标题 + 键值列表）。"""
    findings: dict[str, dict[str, str]] = {}
    current_id: str | None = None

    for raw_line in md_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        m_head = FINDING_HEADING_RE.match(line)
        if m_head:
            fid, title = m_head.group(1), m_head.group(2)
            if fid in findings:
                raise CanvasValidationError([f"findings.md 中存在重复锚点编号: [{fid}]"])
            current_id = fid
            findings[fid] = {"id": fid, "title": title}
            continue
        if current_id is not None:
            m_field = FINDING_FIELD_RE.match(line)
            if m_field:
                key, val = m_field.group(1).lower(), m_field.group(2).strip()
                if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
                    val = val[1:-1]
                findings[current_id][key] = val

    return findings


def _collect_referenced_fids(obj: Any, path: str = "root", acc: list[tuple[str, str]] | None = None) -> list[tuple[str, str]]:
    if acc is None:
        acc = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            sub_path = f"{path}.{k}"
            if k == "finding_ids":
                if isinstance(v, list):
                    for item in v:
                        acc.append((sub_path, str(item)))
            else:
                _collect_referenced_fids(v, sub_path, acc)
    elif isinstance(obj, list):
        for i, item in enumerate(obj):
            _collect_referenced_fids(item, f"{path}[{i}]", acc)
    return acc


def validate_bundle(canvas: dict[str, Any], findings: dict[str, dict[str, str]]) -> None:
    errors: list[str] = []

    if not findings:
        errors.append("findings.md 未解析到任何 `### [F1] 标题` 格式的证据条目")

    # 1. 校验 findings.md 每条证据自身的完整性与分级合法性
    for fid, item in findings.items():
        url = item.get("url", "")
        if not (url.startswith("http://") or url.startswith("https://")):
            errors.append(f"findings.md [{fid}] 缺少合法的 http(s) URL: {url!r}")
        if not item.get("quote"):
            errors.append(f"findings.md [{fid}] 缺少原文摘录字段 `- quote:`")
        tier = item.get("tier", "")
        if tier not in VALID_EVIDENCE_TIERS:
            errors.append(
                f"findings.md [{fid}] `- tier:` 必须属于 {sorted(VALID_EVIDENCE_TIERS)}，当前为 {tier!r}"
            )
        level = item.get("level", "")
        if level not in VALID_SOURCE_LEVELS:
            errors.append(
                f"findings.md [{fid}] `- level:` 必须属于 {sorted(VALID_SOURCE_LEVELS)}，当前为 {level!r}"
            )
        if level == "secondary" and not item.get("secondary_note"):
            errors.append(
                f"findings.md [{fid}] 标记为二手源 (`secondary`)，必须填写 `- secondary_note:` 说明一手源在哪及为何未拿到"
            )
        strength = item.get("strength", "strong")
        if strength not in VALID_STRENGTHS:
            errors.append(
                f"findings.md [{fid}] `- strength:` 必须属于 {sorted(VALID_STRENGTHS)}，当前为 {strength!r}"
            )

    # 2. 校验顶层元数据与检索/截止日期（门控红线 G2）
    meta = canvas.get("meta") or {}
    for req_meta in ("title", "target", "primary_indication", "entry_mode", "retrieved_date", "cutoff_date", "region_scope"):
        if not str(meta.get(req_meta, "")).strip():
            errors.append(f"meta.{req_meta} 不能为空")

    # 3. 校验九宫格信源覆盖矩阵（防漏检硬门禁）
    cov = canvas.get("source_coverage") or {}
    for slot_key, slot_label in REQUIRED_COVERAGE_SLOTS.items():
        slot = cov.get(slot_key)
        if not isinstance(slot, dict):
            errors.append(f"九宫格信源覆盖缺失槽位 `{slot_key}`（{slot_label}）")
            continue
        st = slot.get("status", "")
        if st not in VALID_COVERAGE_STATUS:
            errors.append(
                f"source_coverage.{slot_key}.status 必须为 {sorted(VALID_COVERAGE_STATUS)}（禁止未查），当前为 {st!r}"
            )
        if not str(slot.get("summary", "")).strip():
            errors.append(f"source_coverage.{slot_key}.summary 不能为空")
        if st == "verified" and not (slot.get("finding_ids") or []):
            errors.append(f"source_coverage.{slot_key} 状态为 verified 时必须绑定至少 1 个 finding_ids")
        if st == "dead_end" and len(str(slot.get("dead_end_reason", "")).strip()) < 8:
            errors.append(f"source_coverage.{slot_key} 状态为 dead_end 时必须写明尝试路径与失败原因 (dead_end_reason)")

    # 4. 校验立项裁决与一票否决枪毙标准（门控红线 L1）
    dec = canvas.get("decision") or {}
    verdict = dec.get("verdict", "")
    if verdict not in VALID_VERDICTS:
        errors.append(f"decision.verdict 必须属于 {sorted(VALID_VERDICTS)}，当前为 {verdict!r}")
    if not str(dec.get("headline", "")).strip():
        errors.append("decision.headline（一句话冷酷说明文结论）不能为空")
    kills = dec.get("kill_criteria") or []
    if not isinstance(kills, list) or len(kills) < 2:
        errors.append("decision.kill_criteria 至少需列出 2 条具体可证伪的枪毙/终止红线（拒绝只报喜不报忧）")
    else:
        for i, kc in enumerate(kills):
            for f_name in ("condition", "trigger_metric", "current_signal"):
                if not str((kc or {}).get(f_name, "")).strip():
                    errors.append(f"decision.kill_criteria[{i}].{f_name} 不能为空")

    # 5. 校验患者流与 T0 vs T+Launch 动态洗牌沙盘（门控红线 L2）
    pf = canvas.get("patient_flow") or {}
    t0_year = pf.get("t0_year")
    tl_year = pf.get("t_launch_year")
    if not isinstance(t0_year, int) or not isinstance(tl_year, int) or tl_year <= t0_year:
        errors.append(f"patient_flow 必须提供整数年份且 t_launch_year > t0_year（当前: {t0_year} -> {tl_year}）")
    drivers = pf.get("reshuffle_drivers") or []
    if not isinstance(drivers, list) or len(drivers) < 1:
        errors.append("patient_flow.reshuffle_drivers 必须至少包含 1 条前线截流/耐药洗牌/注册门槛变化推演")
    nodes = pf.get("nodes") or []
    if not isinstance(nodes, list) or len(nodes) < 4:
        errors.append("patient_flow.nodes 至少需拆解 4 个漏斗层级（如总患病 -> 诊断 -> 分型 -> 目标线数切口）")
    else:
        for i, nd in enumerate(nodes):
            for req_n in ("stage_name", "t0_value", "t_launch_value", "delta_direction", "note"):
                if not str((nd or {}).get(req_n, "")).strip():
                    errors.append(f"patient_flow.nodes[{i}].{req_n} 不能为空")
            if not (nd or {}).get("finding_ids"):
                errors.append(f"patient_flow.nodes[{i}] 必须绑定 finding_ids")

    # 6. 校验四把尺子利益相关者视角拆解
    rulers = canvas.get("stakeholder_rulers") or {}
    missing_stk = REQUIRED_STAKEHOLDERS - set(rulers.keys())
    if missing_stk:
        errors.append(f"stakeholder_rulers 缺少角色尺子: {sorted(missing_stk)}")
    for stk_key in REQUIRED_STAKEHOLDERS & set(rulers.keys()):
        r_item = rulers.get(stk_key) or {}
        for req_r in ("core_metric", "current_pain", "product_value_or_gap"):
            if not str(r_item.get(req_r, "")).strip():
                errors.append(f"stakeholder_rulers.{stk_key}.{req_r} 不能为空")
        if not r_item.get("finding_ids"):
            errors.append(f"stakeholder_rulers.{stk_key} 必须绑定 finding_ids")

    # 7. 校验天选适应症五维标尺评分卡（门控红线 L4）
    ind_cards = canvas.get("indication_scorecards") or []
    if not isinstance(ind_cards, list) or len(ind_cards) < 1:
        errors.append("indication_scorecards 至少需包含 1 个适应症五维评估卡")
    else:
        for i, card in enumerate(ind_cards):
            scores = (card or {}).get("scores") or {}
            miss_sc = REQUIRED_INDICATION_SCORES - set(scores.keys())
            if miss_sc:
                errors.append(f"indication_scorecards[{i}].scores 缺少维度: {sorted(miss_sc)}")
            for dim_k, dim_v in scores.items():
                sc_num = (dim_v or {}).get("score")
                if not isinstance(sc_num, (int, float)) or not (1 <= sc_num <= 5):
                    errors.append(f"indication_scorecards[{i}].scores.{dim_k}.score 必须在 1..5 之间")
                if not str((dim_v or {}).get("rationale", "")).strip():
                    errors.append(f"indication_scorecards[{i}].scores.{dim_k}.rationale 不能为空")

    # 8. 校验跨试验对比锁死警示（门控红线 G4 + G5）与失败坟场（门控红线 G9）
    comps = canvas.get("clinical_comparisons") or []
    for i, row in enumerate(comps):
        is_h2h = (row or {}).get("is_head_to_head")
        if not isinstance(is_h2h, bool):
            errors.append(f"clinical_comparisons[{i}].is_head_to_head 必须为布尔值 true/false")
        if is_h2h is False:
            warn = str((row or {}).get("incomparability_warning", "")).strip()
            if len(warn) < 10:
                errors.append(
                    f"clinical_comparisons[{i}] ({(row or {}).get('agent', '?')}) 为非头对头比较，必须填写 >=10 字的 incomparability_warning 说明人群/线数/对照差异"
                )
        if not str((row or {}).get("safety_summary", "")).strip():
            errors.append(f"clinical_comparisons[{i}] ({(row or {}).get('agent', '?')}) 缺少 safety_summary（禁止只写疗效不写安全性）")
        if not (row or {}).get("finding_ids"):
            errors.append(f"clinical_comparisons[{i}] 必须绑定 finding_ids")

    grave = canvas.get("graveyard") or {}
    g_items = grave.get("items") or []
    zero_note = str(grave.get("confirmed_zero_explanation", "")).strip()
    if not g_items and len(zero_note) < 20:
        errors.append("graveyard.items 为空时，必须填写 >=20 字的 confirmed_zero_explanation 说明已穷举 CT.gov/CRL/检索仍无失败项目")
    for i, gi in enumerate(g_items):
        for req_g in ("program", "sponsor", "phase", "why_stopped", "lesson_for_us"):
            if not str((gi or {}).get(req_g, "")).strip():
                errors.append(f"graveyard.items[{i}].{req_g} 不能为空")
        if not (gi or {}).get("death_tags"):
            errors.append(f"graveyard.items[{i}].death_tags 不能为空")
        if not (gi or {}).get("finding_ids"):
            errors.append(f"graveyard.items[{i}] 必须绑定 finding_ids")

    # 9. 全量引用键反查 findings.md（防止悬空引用和幻觉编号）
    all_refs = _collect_referenced_fids(canvas)
    if not all_refs:
        errors.append("canvas_data.json 未引用任何 finding_ids")
    for ref_path, fid in all_refs:
        if fid not in findings:
            errors.append(f"{ref_path} 引用了 findings.md 中不存在的编号: [{fid}]")

    if errors:
        raise CanvasValidationError(errors)


def safe_inline_json(payload: dict[str, Any]) -> str:
    """转义 `</` 与特殊行分隔符，确保内联进 HTML `<script>` 绝对安全不截断。"""
    raw = json.dumps(payload, ensure_ascii=False, indent=2)
    return raw.replace("</", "<\\/").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")


def render_canvas_html(
    canvas_path: Path,
    findings_path: Path,
    out_path: Path | None = None,
    template_path: Path = DEFAULT_TEMPLATE,
    check_only: bool = False,
) -> dict[str, Any]:
    canvas = json.loads(canvas_path.read_text(encoding="utf-8"))
    findings = parse_findings_markdown(findings_path.read_text(encoding="utf-8"))
    validate_bundle(canvas, findings)

    tier_counts = {t: 0 for t in VALID_EVIDENCE_TIERS}
    for f in findings.values():
        tier_counts[f["tier"]] += 1

    summary = {
        "status": "valid",
        "verdict": canvas["decision"]["verdict"],
        "findings_total": len(findings),
        "evidence_tier_counts": tier_counts,
        "coverage_slots_checked": len(REQUIRED_COVERAGE_SLOTS),
        "graveyard_items": len((canvas.get("graveyard") or {}).get("items") or []),
    }

    if check_only:
        return summary

    if not template_path.is_file():
        raise FileNotFoundError(f"未找到画布 HTML 模板: {template_path}")
    if out_path is None:
        raise ValueError("非 --check-only 模式下必须指定 --out 输出 HTML 路径")

    tpl = template_path.read_text(encoding="utf-8")
    if "__TARGETGATE_PAYLOAD__" not in tpl:
        raise RuntimeError(f"模板 {template_path} 缺少 __TARGETGATE_PAYLOAD__ 注入占位符")

    merged_payload = {
        "canvas": canvas,
        "findings": findings,
        "coverage_labels": REQUIRED_COVERAGE_SLOTS,
    }
    html_out = (
        tpl.replace("__TARGETGATE_TITLE__", str(canvas["meta"]["title"]))
        .replace("__TARGETGATE_PAYLOAD__", safe_inline_json(merged_payload))
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(html_out, encoding="utf-8")
    summary["output_html"] = str(out_path)
    summary["bytes"] = len(html_out.encode("utf-8"))
    return summary


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="校验立项证据链并生成单文件离线交互式立项沙盘 HTML")
    p.add_argument("--data", type=Path, required=True, help="canvas_data.json 路径")
    p.add_argument("--findings", type=Path, required=True, help="findings.md 路径")
    p.add_argument("--out", type=Path, help="输出的 *_canvas.html 路径")
    p.add_argument("--template", type=Path, default=DEFAULT_TEMPLATE, help="HTML 模板路径")
    p.add_argument("--check-only", action="store_true", help="仅执行反自欺硬校验，不生成 HTML")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    res = render_canvas_html(
        canvas_path=args.data,
        findings_path=args.findings,
        out_path=args.out,
        template_path=args.template,
        check_only=args.check_only,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
