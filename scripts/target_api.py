#!/usr/bin/env python3
"""靶点立项前端一手数据与全代号底盘穷举脚本（零第三方依赖，纯 Python 3.12 标准库）。

核心解决两个问题：
1. 补齐早期靶点科学底座（Open Targets v4 成药性/在靶毒性/遗传学适应症谱 + ChEMBL + 本地结构化 NCCN）。
2. 堵死漏检黑洞：先用「Open Targets + NIH NCI Thesaurus 新药词表子树 + ChEMBL」构建
   【靶点 -> 全量研发代号/通用名/商品名词典】，再批量穷举 ClinicalTrials.gov（含失败坟场 whyStopped）、
   同适应症跨机制 II/III 期对手、Europe PMC 综述/指南与 openFDA 标签/CRL。

用法:
  python3 scripts/target_api.py profile CALR
  python3 scripts/target_api.py molecules MDM2
  python3 scripts/target_api.py indications CALR --limit 20
  python3 scripts/target_api.py soc kidney
  python3 scripts/target_api.py seed --target CALR --indication "myelofibrosis" --out runs/calr-mf/seed_bundle.json
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

OT_GRAPHQL = "https://api.platform.opentargets.org/api/v4/graphql"
NCIT_BASE = "https://api-evsrest.nci.nih.gov/api/v1"
CHEMBL_BASE = "https://www.ebi.ac.uk/chembl/api/data"
CTGOV_API = "https://clinicaltrials.gov/api/v2/studies"
EPMC_API = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
OPENFDA_API = "https://api.fda.gov"

DEFAULT_GUIDELINE_DIR = Path(
    os.getenv("GUIDELINE_BEST_DIR", "/home/huawei/wshare/guideline/deliverables_best")
)
UA_HEADERS = {
    "User-Agent": "TargetGate/0.1 (pharma target initiation tool)",
    "Accept": "application/json",
}

GRAVEYARD_STATUSES = {"TERMINATED", "WITHDRAWN", "SUSPENDED"}

# 复用 ClinicalTrialCemetery 的失败死因分类体系，供立项墓园面板直接归因
DEATH_TAG_RULES: list[tuple[str, list[str]]] = [
    ("safety", ["toxic", "adverse", "safety", "death", "dlt", "tolerab", "hepatotox", "thrombocytopen", "clinical hold"]),
    ("futility", ["futil", "lack of efficacy", "insufficient efficacy", "no signs of efficacy", "did not meet", "primary endpoint"]),
    ("enrollment_fail", ["accrual", "enroll", "recruit", "slow enrollment", "low accrual"]),
    ("regulatory", ["fda", "regulatory", "crl", "agency"]),
    ("covid_impact", ["covid", "pandemic", "sars-cov-2"]),
    ("business", ["strategic", "business", "priorit", "portfolio", "sponsor decision", "commercial", "repriorit", "funding", "financial"]),
]

CLASS_TITLE_RE = re.compile(
    r"\b(inhibitors?|antagonists?|agonists?|antibodies|antibody|modulators?|degraders?|agents?|therap(?:y|ies)|vaccine)\s*$",
    re.I,
)
IUPAC_NOISE_RE = re.compile(r"[\(\[\{]\d*[RSEZ],\d*|[0-9]+-[a-z]+-[0-9]+-yl", re.I)


def http_get_json(url: str, timeout: float = 25.0, retries: int = 2) -> Any:
    last_exc: Exception | None = None
    for attempt in range(retries + 1):
        req = urllib.request.Request(url, headers=UA_HEADERS)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError:
            raise
        except (TimeoutError, urllib.error.URLError) as exc:
            last_exc = exc
            if attempt < retries:
                time.sleep(0.8 * (attempt + 1))
    assert last_exc is not None
    raise last_exc


def ot_graphql(query: str, variables: dict[str, Any] | None = None, timeout: float = 20.0) -> dict[str, Any]:
    payload = json.dumps({"query": query, "variables": variables or {}}).encode("utf-8")
    headers = {**UA_HEADERS, "Content-Type": "application/json"}
    req = urllib.request.Request(OT_GRAPHQL, data=payload, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "ignore")
        raise RuntimeError(f"Open Targets HTTP {exc.code}: {detail[:400]}") from exc
    if data.get("errors"):
        raise RuntimeError(f"Open Targets GraphQL error: {data['errors']}")
    return data.get("data") or {}


def resolve_ot_target(symbol_or_name: str) -> tuple[str, str]:
    q = """
    query ResolveTarget($q: String!) {
      search(queryString: $q, entityNames: ["target"], page: {index: 0, size: 5}) {
        hits { id name entity }
      }
    }
    """
    hits = ot_graphql(q, {"q": symbol_or_name}).get("search", {}).get("hits", [])
    if not hits:
        raise ValueError(f"Open Targets 未找到靶点: {symbol_or_name!r}")
    upper = symbol_or_name.strip().upper()
    for h in hits:
        if (h.get("name") or "").upper() == upper:
            return h["id"], h["name"]
    return hits[0]["id"], hits[0]["name"]


def fetch_target_profile(symbol_or_name: str) -> dict[str, Any]:
    ensembl_id, _ = resolve_ot_target(symbol_or_name)
    q = """
    query TargetProfile($id: String!) {
      target(ensemblId: $id) {
        id
        approvedSymbol
        approvedName
        biotype
        isEssential
        functionDescriptions
        synonyms { label source }
        pathways { pathway pathwayId }
        tractability { label modality value }
        safetyLiabilities {
          event
          effects { direction dosing }
          biosamples { tissueLabel }
        }
        chemicalProbes {
          id
          drugId
          mechanismOfAction
          isHighQuality
          origin
        }
        drugAndClinicalCandidates {
          count
          rows {
            id
            maxClinicalStage
            drug {
              id
              name
              drugType
              synonyms { label }
              tradeNames { label }
            }
            diseases {
              disease { id name }
            }
          }
        }
      }
    }
    """
    t = ot_graphql(q, {"id": ensembl_id}).get("target")
    if not t:
        raise ValueError(f"Open Targets 无法读取靶点详情: {ensembl_id}")

    tract_by_mod: dict[str, list[str]] = {}
    for item in t.get("tractability") or []:
        if item.get("value"):
            tract_by_mod.setdefault(item.get("modality", "OTHER"), []).append(item.get("label", ""))

    synonyms = sorted({
        s["label"].strip()
        for s in (t.get("synonyms") or [])
        if s.get("label") and len(s["label"].strip()) <= 60
    })

    safety_items = []
    for s in t.get("safetyLiabilities") or []:
        tissues = sorted({b["tissueLabel"] for b in (s.get("biosamples") or []) if b.get("tissueLabel")})
        effects = [
            f"{ef.get('direction', '')} ({ef.get('dosing', '')})".strip(" ()")
            for ef in (s.get("effects") or [])
            if ef.get("direction") or ef.get("dosing")
        ]
        safety_items.append({
            "event": s.get("event") or "",
            "tissues": tissues,
            "effects": effects,
        })

    cand_rows = (t.get("drugAndClinicalCandidates") or {}).get("rows") or []
    return {
        "ensembl_id": t["id"],
        "approved_symbol": t["approvedSymbol"],
        "approved_name": t["approvedName"],
        "biotype": t.get("biotype") or "",
        "is_essential_gene": bool(t.get("isEssential")),
        "synonyms": synonyms,
        "functions": (t.get("functionDescriptions") or [])[:3],
        "pathways": [
            {"id": p.get("pathwayId", ""), "name": p.get("pathway", "")}
            for p in (t.get("pathways") or [])[:15]
        ],
        "tractability_positive": tract_by_mod,
        "safety_liabilities": safety_items,
        "high_quality_probes": [
            {
                "id": p.get("id", ""),
                "drug_id": p.get("drugId", ""),
                "moa": p.get("mechanismOfAction", ""),
                "origin": p.get("origin", []),
            }
            for p in (t.get("chemicalProbes") or [])
            if p.get("isHighQuality")
        ],
        "ot_clinical_candidates_count": (t.get("drugAndClinicalCandidates") or {}).get("count", 0),
        "_ot_candidate_rows": cand_rows,
        "sources": [f"https://platform.opentargets.org/target/{t['id']}"],
    }


def fetch_target_indications(symbol_or_name: str, limit: int = 20) -> dict[str, Any]:
    ensembl_id, resolved_symbol = resolve_ot_target(symbol_or_name)
    q = """
    query TargetIndications($id: String!, $size: Int!) {
      target(ensemblId: $id) {
        id
        approvedSymbol
        associatedDiseases(page: {index: 0, size: $size}) {
          count
          rows {
            score
            datatypeScores { id score }
            disease {
              id
              name
              therapeuticAreas { id name }
            }
          }
        }
      }
    }
    """
    t = ot_graphql(q, {"id": ensembl_id, "size": limit}).get("target") or {}
    assoc = t.get("associatedDiseases") or {}
    rows = []
    for r in assoc.get("rows") or []:
        d = r.get("disease") or {}
        dt_scores = {x["id"]: round(x["score"], 4) for x in (r.get("datatypeScores") or [])}
        rows.append({
            "disease_id": d.get("id", ""),
            "disease_name": d.get("name", ""),
            "overall_score": round(r.get("score", 0.0), 4),
            "datatype_scores": dt_scores,
            "therapeutic_areas": [a.get("name", "") for a in (d.get("therapeuticAreas") or [])],
            "ot_url": f"https://platform.opentargets.org/evidence/{ensembl_id}/{d.get('id', '')}",
        })
    return {
        "ensembl_id": ensembl_id,
        "approved_symbol": t.get("approvedSymbol") or resolved_symbol,
        "total_associated_diseases": assoc.get("count", 0),
        "returned": len(rows),
        "indications": rows,
    }


def _clean_drug_aliases(raw_names: list[str], target_tokens: set[str]) -> list[str]:
    """过滤超长 IUPAC 化学名与纯靶点泛称，只保留可检索的通用名、商品名与研发代号。"""
    cleaned: set[str] = set()
    for raw in raw_names:
        s = (raw or "").strip()
        if not s or len(s) < 3 or len(s) > 45:
            continue
        if IUPAC_NOISE_RE.search(s):
            continue
        if s.lower() in target_tokens:
            continue
        s_without_targets = s.lower()
        for tk in target_tokens:
            if tk:
                s_without_targets = s_without_targets.replace(tk, "")
        if CLASS_TITLE_RE.search(s) and not re.search(r"\d", s_without_targets):
            continue
        cleaned.add(s)
        # 提取尾部的研发代号（如 "MDM2 Antagonist ASTX295" -> "ASTX295"）
        m = re.search(r"\b([A-Z]{2,6}[- ]?\d{3,8}[A-Za-z]?)\b$", s)
        if m:
            code = m.group(1)
            cleaned.add(code)
            if "-" in code:
                cleaned.add(code.replace("-", " "))
            elif " " in code:
                cleaned.add(code.replace(" ", "-"))
    return sorted(cleaned)


def _build_target_regex(symbol: str, approved_name: str, synonyms: list[str]) -> re.Pattern[str]:
    tokens = {symbol}
    if approved_name and len(approved_name) <= 35:
        first_chunk = approved_name.split(",")[0].split("(")[0].strip()
        if len(first_chunk) >= 4:
            tokens.add(first_chunk)
    for syn in synonyms:
        syn_clean = syn.strip()
        # 只纳长度适中、不像常见英文普通词的核心同义符（如 HDM2, ERp60, B7-H3）
        if 3 <= len(syn_clean) <= 18 and re.match(r"^[A-Za-z0-9][A-Za-z0-9\-/]*$", syn_clean):
            if any(ch.isdigit() for ch in syn_clean) or syn_clean.isupper():
                tokens.add(syn_clean)
    # 同时支持 CALRmut / mutCALR 这类融合写法
    escaped = sorted((re.escape(tk) for tk in tokens if tk), key=len, reverse=True)
    pat = r"(?<![A-Za-z])(?:" + "|".join(escaped) + r")(?:mut|wt)?(?![A-Za-z])|mut(?:" + "|".join(escaped) + r")"
    return re.compile(pat, re.I)


def _fetch_ncit_molecules(symbol: str, approved_name: str, synonyms: list[str]) -> list[dict[str, Any]]:
    target_re = _build_target_regex(symbol, approved_name, synonyms)
    queries = [
        f"{symbol} Inhibitor",
        f"Anti-{symbol}",
        f"{symbol} Antagonist",
        f"{symbol} Degrader",
    ]
    if approved_name and len(approved_name) <= 35:
        queries.append(approved_name)

    candidate_codes: set[str] = set()
    class_codes: set[str] = set()

    def _run_ncit_query(q: str) -> list[dict[str, Any]]:
        url = f"{NCIT_BASE}/concept/ncit/search?" + urllib.parse.urlencode({
            "term": q,
            "pageSize": 40,
            "include": "summary",
        })
        return (http_get_json(url).get("concepts") or [])

    with ThreadPoolExecutor(max_workers=5) as pool:
        query_batches = list(pool.map(_run_ncit_query, queries))

    for concepts in query_batches:
        for c in concepts:
            code = c.get("code", "")
            name = c.get("name", "")
            syn_texts = [name] + [s.get("name", "") for s in (c.get("synonyms") or [])]
            if not any(target_re.search(txt) for txt in syn_texts):
                continue
            sem_types = {
                p.get("value", "")
                for p in (c.get("properties") or [])
                if p.get("type") == "Semantic_Type"
            }
            if CLASS_TITLE_RE.search(name) and not re.search(r"\d", name.replace(symbol, "")):
                class_codes.add(code)
            elif "Pharmacologic Substance" in sem_types:
                candidate_codes.add(code)

    for cls_code in sorted(class_codes)[:6]:
        desc_url = f"{NCIT_BASE}/concept/ncit/{cls_code}/descendants?maxLevel=3"
        try:
            desc_list = http_get_json(desc_url)
        except urllib.error.HTTPError:
            continue
        for d in desc_list or []:
            if d.get("code"):
                candidate_codes.add(d["code"])

    if not candidate_codes:
        return []

    codes_sorted = sorted(candidate_codes)
    detailed: list[dict[str, Any]] = []
    for idx in range(0, len(codes_sorted), 25):
        batch = ",".join(codes_sorted[idx : idx + 25])
        batch_url = f"{NCIT_BASE}/concept/ncit?list={batch}&include=summary"
        items = http_get_json(batch_url)
        for c in items or []:
            sem_types = {
                p.get("value", "")
                for p in (c.get("properties") or [])
                if p.get("type") == "Semantic_Type"
            }
            if "Pharmacologic Substance" not in sem_types:
                continue
            name = c.get("name", "")
            if CLASS_TITLE_RE.search(name) and not re.search(r"\d", name.replace(symbol, "")):
                continue
            raw_syns = [name] + [s.get("name", "") for s in (c.get("synonyms") or [])]
            detailed.append({
                "ncit_code": c.get("code", ""),
                "preferred_name": name,
                "raw_synonyms": raw_syns,
                "source": f"https://ncithesaurus.nci.nih.gov/ncitbrowser/ConceptReport.jsp?dictionary=NCI_Thesaurus&code={c.get('code', '')}",
            })
    return detailed


def _fetch_chembl_molecules(symbol: str) -> list[dict[str, Any]]:
    search_url = f"{CHEMBL_BASE}/target/search.json?" + urllib.parse.urlencode({"q": symbol, "limit": 5})
    data = http_get_json(search_url)
    target_chembl_id = None
    for t in data.get("targets") or []:
        if t.get("organism") == "Homo sapiens" and t.get("target_type") in ("SINGLE PROTEIN", "PROTEIN COMPLEX"):
            comps = t.get("target_components") or []
            syms = {
                s.get("component_synonym", "").upper()
                for comp in comps
                for s in (comp.get("target_component_synonyms") or [])
            }
            if symbol.upper() in syms or symbol.upper() in (t.get("pref_name") or "").upper():
                target_chembl_id = t.get("target_chembl_id")
                break
    if not target_chembl_id:
        return []

    mech_url = f"{CHEMBL_BASE}/mechanism.json?" + urllib.parse.urlencode({
        "target_chembl_id": target_chembl_id,
        "limit": 100,
    })
    mechs = http_get_json(mech_url).get("mechanisms") or []
    mol_ids = sorted({m["molecule_chembl_id"] for m in mechs if m.get("molecule_chembl_id")})
    results: list[dict[str, Any]] = []
    for idx in range(0, len(mol_ids), 25):
        batch = ",".join(mol_ids[idx : idx + 25])
        mol_url = f"{CHEMBL_BASE}/molecule.json?molecule_chembl_id__in={batch}&limit=50"
        mols = http_get_json(mol_url).get("molecules") or []
        for m in mols:
            cid = m.get("molecule_chembl_id", "")
            pref = m.get("pref_name") or cid
            syns = [pref] + [
                s.get("molecule_synonym", "")
                for s in (m.get("molecule_synonyms") or [])
                if s.get("molecule_synonym")
            ]
            results.append({
                "chembl_id": cid,
                "preferred_name": pref,
                "max_phase": m.get("max_phase"),
                "molecule_type": m.get("molecule_type") or "",
                "raw_synonyms": syns,
                "source": f"https://www.ebi.ac.uk/chembl/compound_report_card/{cid}/",
            })
    return results


def fetch_target_molecules(symbol_or_name: str, profile_cache: dict[str, Any] | None = None) -> dict[str, Any]:
    prof = profile_cache or fetch_target_profile(symbol_or_name)
    symbol = prof["approved_symbol"]
    approved_name = prof["approved_name"]
    target_tokens = {symbol.lower(), approved_name.lower()} | {s.lower() for s in prof["synonyms"]}

    merged: dict[str, dict[str, Any]] = {}
    alias_to_key: dict[str, str] = {}

    def upsert(
        pref_name: str,
        raw_aliases: list[str],
        source_tag: str,
        source_url: str,
        stage: str = "",
        modality: str = "",
        extra_ids: dict[str, str] | None = None,
    ) -> None:
        aliases = _clean_drug_aliases([pref_name] + raw_aliases, target_tokens)
        if not aliases:
            return
        matched_key = None
        for a in aliases:
            k = re.sub(r"[\s\-]+", "", a.lower())
            if k in alias_to_key:
                matched_key = alias_to_key[k]
                break
        if matched_key is None:
            matched_key = re.sub(r"[\s\-]+", "", aliases[0].lower())
            merged[matched_key] = {
                "preferred_name": pref_name,
                "aliases": set(),
                "modality": modality,
                "max_stage_hint": stage,
                "ids": {},
                "discovered_by": set(),
                "sources": set(),
            }
        rec = merged[matched_key]
        # 优先使用简短干净的 INN 通用名做展示主名
        if len(pref_name) < len(rec["preferred_name"]) and not re.match(r"^CHEMBL\d+$", pref_name):
            rec["preferred_name"] = pref_name
        rec["aliases"].update(aliases)
        if modality and not rec["modality"]:
            rec["modality"] = modality
        if stage and not rec["max_stage_hint"]:
            rec["max_stage_hint"] = str(stage)
        if extra_ids:
            rec["ids"].update({k: v for k, v in extra_ids.items() if v})
        rec["discovered_by"].add(source_tag)
        if source_url:
            rec["sources"].add(source_url)
        for a in aliases:
            alias_to_key[re.sub(r"[\s\-]+", "", a.lower())] = matched_key

    # 1. Open Targets 候选分子
    for row in prof.get("_ot_candidate_rows") or []:
        drug = row.get("drug") or {}
        if not drug.get("name"):
            continue
        raw_syns = (
            [s["label"] for s in (drug.get("synonyms") or []) if s.get("label")]
            + [t["label"] for t in (drug.get("tradeNames") or []) if t.get("label")]
        )
        upsert(
            pref_name=drug["name"],
            raw_aliases=raw_syns,
            source_tag="open_targets",
            source_url=f"https://platform.opentargets.org/drug/{drug.get('id', '')}",
            stage=str(row.get("maxClinicalStage") or ""),
            modality=drug.get("drugType") or "",
            extra_ids={"chembl_id": drug.get("id", "")},
        )

    # 2. NIH NCI Thesaurus 新药词表与抑制剂子树（补齐最新研发代号）
    for item in _fetch_ncit_molecules(symbol, approved_name, prof["synonyms"]):
        upsert(
            pref_name=item["preferred_name"],
            raw_aliases=item["raw_synonyms"],
            source_tag="nci_thesaurus",
            source_url=item["source"],
            extra_ids={"ncit_code": item["ncit_code"]},
        )

    # 3. ChEMBL 靶点机制库
    for item in _fetch_chembl_molecules(symbol):
        upsert(
            pref_name=item["preferred_name"],
            raw_aliases=item["raw_synonyms"],
            source_tag="chembl",
            source_url=item["source"],
            stage=f"PHASE_{item['max_phase']}" if item.get("max_phase") else "",
            modality=item.get("molecule_type") or "",
            extra_ids={"chembl_id": item["chembl_id"]},
        )

    # 过滤掉把盐基后缀拆成两条的情况（仅合并展示排序）
    molecules_out = []
    for rec in merged.values():
        aliases_sorted = sorted(rec["aliases"], key=lambda x: (len(x), x.lower()))
        # 为 ClinicalTrials.gov 挑选最有区分度的前 4 个检索词（INN + 核心研发代号）
        ctgov_terms = _pick_ctgov_query_terms(rec["preferred_name"], aliases_sorted)
        molecules_out.append({
            "preferred_name": rec["preferred_name"],
            "aliases": aliases_sorted,
            "ctgov_query_terms": ctgov_terms,
            "modality": rec["modality"],
            "max_stage_hint": rec["max_stage_hint"],
            "ids": rec["ids"],
            "discovered_by": sorted(rec["discovered_by"]),
            "sources": sorted(rec["sources"]),
        })

    molecules_out.sort(key=lambda m: (0 if len(m["discovered_by"]) > 1 else 1, m["preferred_name"].lower()))
    return {
        "ensembl_id": prof["ensembl_id"],
        "approved_symbol": symbol,
        "approved_name": approved_name,
        "molecule_count": len(molecules_out),
        "source_breakdown": {
            "open_targets": sum(1 for m in molecules_out if "open_targets" in m["discovered_by"]),
            "nci_thesaurus": sum(1 for m in molecules_out if "nci_thesaurus" in m["discovered_by"]),
            "chembl": sum(1 for m in molecules_out if "chembl" in m["discovered_by"]),
        },
        "molecules": molecules_out,
    }


def _pick_ctgov_query_terms(preferred: str, aliases: list[str]) -> list[str]:
    picked: list[str] = []
    seen_exact: set[str] = set()

    def add(term: str) -> None:
        key = term.strip().lower()
        if key and key not in seen_exact and len(term) <= 36:
            seen_exact.add(key)
            picked.append(term.strip())

    if len(preferred) <= 32 and " " not in preferred.strip():
        add(preferred)
    # 研发代号在 CT.gov 中有连字符版（JNJ-88549968）与无连字符版（INCA033989）都要保留
    hyphen_codes = [a for a in aliases if re.match(r"^[A-Za-z]{2,6}-\d{3,8}[A-Za-z]?$", a)]
    compact_codes = [a for a in aliases if re.match(r"^[A-Za-z]{2,6}\d{3,8}[A-Za-z]?$", a)]
    spaced_codes = [a for a in aliases if re.match(r"^[A-Za-z]{2,6} \d{3,8}[A-Za-z]?$", a)]
    for a in hyphen_codes + compact_codes + spaced_codes:
        add(a)
        if len(picked) >= 4:
            return picked[:4]
    for a in aliases:
        if re.match(r"^[A-Za-z]{5,24}$", a):
            add(a)
        if len(picked) >= 4:
            return picked[:4]
    if not picked and aliases:
        first_token = aliases[0].split("/")[0].split()[0]
        add(first_token if len(first_token) >= 4 else aliases[0][:36])
    return picked[:4]


def classify_death_tags(why_stopped: str) -> list[str]:
    if not why_stopped:
        return ["unspecified"]
    lower = why_stopped.lower()
    tags = [tag for tag, kws in DEATH_TAG_RULES if any(kw in lower for kw in kws)]
    return tags or ["other"]


def _parse_ctgov_study(study: dict[str, Any], matched_by: str = "") -> dict[str, Any]:
    p = study.get("protocolSection") or {}
    ident = p.get("identificationModule") or {}
    status_mod = p.get("statusModule") or {}
    design = p.get("designModule") or {}
    arms = p.get("armsInterventionsModule") or {}
    outcomes = p.get("outcomesModule") or {}
    spons = p.get("sponsorCollaboratorsModule") or {}
    cond = p.get("conditionsModule") or {}

    nct = ident.get("nctId", "")
    status = status_mod.get("overallStatus", "")
    why_stopped = status_mod.get("whyStopped", "")
    rec = {
        "nct": nct,
        "url": f"https://clinicaltrials.gov/study/{nct}" if nct else "",
        "history_url": f"https://clinicaltrials.gov/study/{nct}?tab=history" if nct else "",
        "title": ident.get("briefTitle", ""),
        "acronym": ident.get("acronym", ""),
        "status": status,
        "why_stopped": why_stopped,
        "death_tags": classify_death_tags(why_stopped) if status in GRAVEYARD_STATUSES else [],
        "phases": design.get("phases") or [],
        "enrollment": (design.get("enrollmentInfo") or {}).get("count"),
        "lead_sponsor": (spons.get("leadSponsor") or {}).get("name", ""),
        "conditions": cond.get("conditions") or [],
        "interventions": [
            f"{i.get('type', '')}: {i.get('name', '')}"
            for i in (arms.get("interventions") or [])
        ],
        "arms": [
            f"{a.get('label', '')} ({a.get('type', '')})"
            for a in (arms.get("armGroups") or [])
        ],
        "primary_outcomes": [
            o.get("measure", "") for o in (outcomes.get("primaryOutcomes") or [])
        ][:3],
        "start_date": (status_mod.get("startDateStruct") or {}).get("date", ""),
        "primary_completion": (status_mod.get("primaryCompletionDateStruct") or {}).get("date", ""),
        "has_results": bool(study.get("resultsSection")),
        "matched_by": [matched_by] if matched_by else [],
    }
    return rec


def query_ctgov(params: dict[str, str], max_records: int = 200, matched_by: str = "") -> list[dict[str, Any]]:
    q_params = {"format": "json", "pageSize": str(min(max_records, 100)), **params}
    studies_out: list[dict[str, Any]] = []
    token: str | None = None
    while True:
        if token:
            q_params["pageToken"] = token
        url = f"{CTGOV_API}?{urllib.parse.urlencode(q_params)}"
        data = http_get_json(url)
        for s in data.get("studies") or []:
            studies_out.append(_parse_ctgov_study(s, matched_by=matched_by))
        token = data.get("nextPageToken")
        if not token or len(studies_out) >= max_records:
            break
    return studies_out[:max_records]


def lookup_local_soc(keyword: str, guideline_dir: Path = DEFAULT_GUIDELINE_DIR) -> dict[str, Any]:
    if not guideline_dir.is_dir():
        return {"matched": False, "reason": f"未找到本地指南目录: {guideline_dir}", "guidelines": []}

    kw = keyword.strip().lower()
    alias_map = {
        "nsclc": "nscl",
        "lung": "nscl",
        "非小细胞肺癌": "nscl",
        "肺癌": "nscl",
        "kidney": "kidney",
        "rcc": "kidney",
        "renal": "kidney",
        "肾癌": "kidney",
        "colon": "colon",
        "crc": "colon",
        "colorectal": "colon",
        "结肠癌": "colon",
        "结直肠癌": "colon",
        "melanoma": "melanoma",
        "黑色素瘤": "melanoma",
    }
    mapped_stem = next((v for k, v in alias_map.items() if k in kw), kw)

    matched_files = [
        p for p in sorted(guideline_dir.glob("*_best.json"))
        if mapped_stem in p.stem.lower() or kw in p.stem.lower()
    ]
    if not matched_files:
        # 再检查文件内 meta.guideline / meta.label
        for p in sorted(guideline_dir.glob("*_best.json")):
            meta = (json.loads(p.read_text("utf-8")).get("meta") or {})
            hay = f"{meta.get('guideline', '')} {meta.get('label', '')}".lower()
            if kw in hay:
                matched_files.append(p)

    if not matched_files:
        return {
            "matched": False,
            "keyword": keyword,
            "available_local_guidelines": [p.stem for p in sorted(guideline_dir.glob("*_best.json"))],
            "note": "本地 guideline 仓库未覆盖该病种，请按信源手册走 Europe PMC / 医脉通 / 解读文四级指南阶梯。",
        }

    out_guides = []
    for p in matched_files:
        bundle = json.loads(p.read_text("utf-8"))
        meta = bundle.get("meta") or {}
        by_thread: dict[str, list[dict[str, Any]]] = {}
        for row in bundle.get("rows") or []:
            if not row.get("regimen_clean"):
                continue
            pf = row.get("population_facets") or {}
            threads = [t.get("label") for t in (pf.get("atomic_threads") or []) if t.get("label")]
            thread_key = " / ".join(threads) if threads else (row.get("treatment_thread") or "未分线")
            by_thread.setdefault(thread_key, []).append({
                "rec_id": row.get("rec_id", ""),
                "page_code": row.get("page_code", ""),
                "regimen_clean": row.get("regimen_clean", ""),
                "preference": row.get("preference", ""),
                "nccn_category": row.get("nccn_category", ""),
                "sub_indication": pf.get("sub_indication", ""),
                "histology": pf.get("histology", ""),
                "biomarker": row.get("biomarker", ""),
                "key_trials": row.get("key_trials", ""),
            })
        out_guides.append({
            "file": str(p),
            "guideline": meta.get("guideline", ""),
            "version": meta.get("version", ""),
            "version_date": meta.get("version_date", ""),
            "threads": by_thread,
        })
    return {"matched": True, "keyword": keyword, "guidelines": out_guides}


def query_epmc_lit(query: str, limit: int = 15) -> list[dict[str, Any]]:
    params = urllib.parse.urlencode({
        "query": query,
        "format": "json",
        "resultType": "core",
        "pageSize": str(min(limit, 50)),
    })
    data = http_get_json(f"{EPMC_API}?{params}")
    papers = []
    for r in (data.get("resultList") or {}).get("result") or []:
        pmid = r.get("pmid", "")
        pmcid = r.get("pmcid", "")
        doi = r.get("doi", "")
        url = (
            f"https://europepmc.org/article/PMC/{pmcid}" if pmcid
            else f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/" if pmid
            else f"https://doi.org/{doi}" if doi
            else ""
        )
        papers.append({
            "title": r.get("title", ""),
            "year": r.get("pubYear", ""),
            "journal": r.get("journalTitle", ""),
            "pmid": pmid,
            "cited_by": r.get("citedByCount", 0),
            "open_access": r.get("isOpenAccess") == "Y",
            "url": url,
            "abstract_snippet": (r.get("abstractText") or "")[:500],
        })
    return papers[:limit]


def query_openfda_crl(term: str, limit: int = 10) -> list[dict[str, Any]]:
    url = f"{OPENFDA_API}/transparency/crl.json?" + urllib.parse.urlencode({
        "search": f'"{term}"',
        "limit": str(limit),
    })
    try:
        data = http_get_json(url, timeout=15.0)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return []
        raise
    out = []
    for r in data.get("results") or []:
        out.append({
            "application_number": r.get("application_number", ""),
            "drug_name": r.get("proprietary_name") or r.get("established_name") or "",
            "sponsor": r.get("applicant_name") or "",
            "letter_date": r.get("letter_date") or "",
            "url": r.get("pdf_url") or "https://open.fda.gov/apis/transparency/completeresponseletters/",
        })
    return out


def run_seed_exhaustion(target: str, indication: str | None = None, out_path: Path | None = None) -> dict[str, Any]:
    """一键防偷懒底盘穷举：先建全分子代号字典，再扫穿全球临床、坟场、跨机制对手、文献与监管库。"""
    today = dt.date.today().isoformat()
    profile = fetch_target_profile(target)
    symbol = profile["approved_symbol"]
    mol_bundle = fetch_target_molecules(symbol, profile_cache=profile)
    ind_bundle = fetch_target_indications(symbol, limit=20)
    # 清理内部缓存字段
    profile.pop("_ot_candidate_rows", None)

    # 1. 按【靶点词 + 全分子代号词典】穷举 ClinicalTrials.gov，按 NCT 去重
    trials_by_nct: dict[str, dict[str, Any]] = {}
    queried_terms: list[str] = []

    def merge_studies(studies: list[dict[str, Any]], tag: str) -> None:
        for s in studies:
            nct = s["nct"]
            if not nct:
                continue
            if nct not in trials_by_nct:
                trials_by_nct[nct] = s
            elif tag and tag not in trials_by_nct[nct]["matched_by"]:
                trials_by_nct[nct]["matched_by"].append(tag)

    # 1a + 1b. 并行执行靶点词与全分子代号词典的 ClinicalTrials.gov 检索
    ctgov_jobs: list[tuple[dict[str, str], int, str, str]] = []
    for t_term in [symbol, f"anti-{symbol}", f"{symbol} inhibitor"]:
        ctgov_jobs.append(({"query.term": f'"{t_term}"'}, 150, t_term, f"term:{t_term}"))
    for mol in mol_bundle["molecules"][:35]:
        for q_term in mol["ctgov_query_terms"]:
            ctgov_jobs.append(({"query.intr": f'"{q_term}"'}, 100, mol["preferred_name"], f"intr:{q_term}"))

    queried_terms = [job[3] for job in ctgov_jobs]
    with ThreadPoolExecutor(max_workers=6) as pool:
        job_results = list(pool.map(lambda jb: (jb[2], query_ctgov(jb[0], jb[1], jb[2])), ctgov_jobs))

    for tag, studies in job_results:
        merge_studies(studies, tag)

    all_target_trials = list(trials_by_nct.values())
    # 只保留真正在标题或干预物里命中药物/靶点（排除纯生物标志物观察试验噪音，但单独计入统计）
    graveyard_trials = [t for t in all_target_trials if t["status"] in GRAVEYARD_STATUSES]
    active_or_completed_trials = [t for t in all_target_trials if t["status"] not in GRAVEYARD_STATUSES]

    # 2-4. 并行拉取：同适应症跨机制 II/III 期管线、靶点近4年综述、指南文献、FDA CRL 拒批信
    local_soc: dict[str, Any] = lookup_local_soc(indication) if indication else {"matched": False}
    crl_terms = [symbol] + [m["preferred_name"] for m in mol_bundle["molecules"][:6]]

    with ThreadPoolExecutor(max_workers=6) as pool:
        fut_p3 = pool.submit(
            query_ctgov, {"query.cond": indication, "aggFilters": "phase:3"}, 150, f"cond:{indication}:P3"
        ) if indication else None
        fut_p2 = pool.submit(
            query_ctgov, {"query.cond": indication, "aggFilters": "phase:2"}, 150, f"cond:{indication}:P2"
        ) if indication else None
        fut_guide = pool.submit(
            query_epmc_lit,
            f'(TITLE:"Guideline" OR TITLE:"Guidelines" OR TITLE:"Consensus") AND TITLE:"{indication}"',
            15,
        ) if indication else None
        fut_rev = pool.submit(
            query_epmc_lit,
            f'TITLE:"{symbol}" AND PUB_TYPE:"Review" AND (PUB_YEAR:2023 OR PUB_YEAR:2024 OR PUB_YEAR:2025 OR PUB_YEAR:2026)',
            15,
        )
        fut_crls = [pool.submit(query_openfda_crl, term, 5) for term in crl_terms]

        indication_competitors: list[dict[str, Any]] = []
        if fut_p3 and fut_p2:
            comp_by_nct: dict[str, dict[str, Any]] = {}
            for st in fut_p3.result() + fut_p2.result():
                if st["nct"] and st["nct"] not in comp_by_nct:
                    comp_by_nct[st["nct"]] = st
            indication_competitors = list(comp_by_nct.values())

        indication_guidelines_lit = fut_guide.result() if fut_guide else []
        target_reviews = fut_rev.result()
        crl_hits: list[dict[str, Any]] = []
        for f_crl in fut_crls:
            for hit in f_crl.result():
                if hit not in crl_hits:
                    crl_hits.append(hit)

    bundle = {
        "meta": {
            "generated_at": today,
            "target_input": target,
            "approved_symbol": symbol,
            "indication_input": indication or "",
            "patent_blind_window_note": "公开专利存在自优先权日起 18 个月保密盲窗；未发壁报与融资通稿的极早期水下项目不在任何公开库覆盖范围内。",
        },
        "summary_counts": {
            "discovered_molecules": mol_bundle["molecule_count"],
            "molecule_sources": mol_bundle["source_breakdown"],
            "ctgov_queries_executed": len(queried_terms),
            "target_trials_total": len(all_target_trials),
            "target_trials_active_or_completed": len(active_or_completed_trials),
            "target_trials_graveyard": len(graveyard_trials),
            "indication_phase2_3_competitors": len(indication_competitors),
            "target_recent_reviews": len(target_reviews),
            "fda_crl_hits": len(crl_hits),
            "local_nccn_matched": bool(local_soc.get("matched")),
        },
        "target_profile": profile,
        "molecule_dictionary": mol_bundle["molecules"],
        "associated_indications": ind_bundle["indications"],
        "target_trials_active_or_completed": active_or_completed_trials,
        "target_trials_graveyard": graveyard_trials,
        "indication_phase2_3_competitors": indication_competitors,
        "local_nccn_soc": local_soc,
        "target_recent_reviews": target_reviews,
        "indication_guidelines_lit": indication_guidelines_lit,
        "fda_crl_hits": crl_hits,
        "mandatory_browser_followups": [
            f"中国 CDE 平台补盲: uv run --project /home/huawei/wshare/DogNose python scripts/pharma.py cn '<{symbol}及核心分子中文名>' --only cde",
            f"招股书/10-K 竞争表交叉对账: uv run --project /home/huawei/wshare/DogNose python scripts/search.py '{symbol} 招股书 竞争格局 site:hkexnews.hk'",
            f"ByDrug 医药公众号管线盘点表: 检索 https://bydrug.pharmcube.com/news?searchKey={urllib.parse.quote(symbol)}&page=0 并用 fetch.py --raw 抽表格做差集对账",
            f"近 2 年核心专利同族: 用 search.py 定位 Google Patents 后执行 fetch.py <专利URL> --raw",
        ],
    }

    if out_path:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(bundle, ensure_ascii=False, indent=2), encoding="utf-8")

    return bundle


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="TargetGate 靶点立项科学底座与全代号穷举工具")
    sub = p.add_subparsers(dest="cmd", required=True)

    p_prof = sub.add_parser("profile", help="查询靶点生物学、多模态成药性、在靶安全性与化学探针")
    p_prof.add_argument("target", help="靶点基因符号或英文名，如 CALR / MDM2")

    p_mol = sub.add_parser("molecules", help="三源并集构建【靶点 -> 全量分子研发代号/通用名词典】")
    p_mol.add_argument("target", help="靶点基因符号或英文名，如 CALR / MDM2")

    p_ind = sub.add_parser("indications", help="查询靶点关联适应症谱与遗传学/文献证据分项得分")
    p_ind.add_argument("target", help="靶点基因符号或英文名")
    p_ind.add_argument("--limit", type=int, default=20, help="返回适应症条数（默认 20）")

    p_soc = sub.add_parser("soc", help="查询本地 guideline 仓库已结构化的一手 NCCN 标准治疗方案")
    p_soc.add_argument("keyword", help="癌种英文或中文关键词，如 nsclc / kidney / colon / melanoma")
    p_soc.add_argument("--guideline-dir", type=Path, default=DEFAULT_GUIDELINE_DIR)

    p_seed = sub.add_parser("seed", help="一键执行全代号底盘穷举并生成 seed_bundle.json")
    p_seed.add_argument("--target", required=True, help="靶点基因符号，如 CALR / MDM2")
    p_seed.add_argument("--indication", default="", help="可选：目标适应症英文名，如 myelofibrosis")
    p_seed.add_argument("--out", type=Path, help="输出 JSON 路径，如 runs/calr-mf/seed_bundle.json")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.cmd == "profile":
        res = fetch_target_profile(args.target)
        res.pop("_ot_candidate_rows", None)
    elif args.cmd == "molecules":
        res = fetch_target_molecules(args.target)
    elif args.cmd == "indications":
        res = fetch_target_indications(args.target, limit=args.limit)
    elif args.cmd == "soc":
        res = lookup_local_soc(args.keyword, guideline_dir=args.guideline_dir)
    elif args.cmd == "seed":
        bundle = run_seed_exhaustion(
            target=args.target,
            indication=args.indication or None,
            out_path=args.out,
        )
        if args.out:
            res = {
                "saved_to": str(args.out),
                "meta": bundle["meta"],
                "summary_counts": bundle["summary_counts"],
                "sample_molecules": [m["preferred_name"] for m in bundle["molecule_dictionary"][:15]],
                "mandatory_browser_followups": bundle["mandatory_browser_followups"],
            }
        else:
            res = bundle
    else:
        raise ValueError(f"未知子命令: {args.cmd}")

    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
