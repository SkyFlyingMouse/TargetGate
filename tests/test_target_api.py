from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import target_api  # noqa: E402


class TestTargetApiHelpers(unittest.TestCase):
    def test_clean_drug_aliases_extracts_dev_codes_and_filters_iupac_noise(self) -> None:
        raw = [
            "Anti-mutCALR Monoclonal Antibody INCA033989",
            "JNJ-88549968",
            "CALR",
            "MDM2 Inhibitor",
            "(3R,5S)-1-[(2S)-2-amino-4-methylpentanoyl]-5-methylpyrrolidine",
            "Navtemadlin",
            "KRT 232",
        ]
        cleaned = target_api._clean_drug_aliases(raw, target_tokens={"calr", "calreticulin", "mdm2"})
        self.assertIn("INCA033989", cleaned)
        self.assertIn("JNJ-88549968", cleaned)
        self.assertIn("JNJ 88549968", cleaned)
        self.assertIn("KRT-232", cleaned)
        self.assertIn("Navtemadlin", cleaned)
        # 纯靶点名、泛称类标题和超长 IUPAC 构型噪音应被剔除
        self.assertNotIn("CALR", cleaned)
        self.assertNotIn("MDM2 Inhibitor", cleaned)
        self.assertFalse(any("methylpyrrolidine" in item for item in cleaned))

    def test_pick_ctgov_query_terms_keeps_both_hyphen_and_compact_codes(self) -> None:
        terms = target_api._pick_ctgov_query_terms(
            "Anti-CD3/Anti-mutCALR Bispecific Antibody JNJ-88549968",
            ["INCA033989", "JNJ-88549968", "JNJ 88549968", "mutCALR-TCE"],
        )
        self.assertIn("JNJ-88549968", terms)
        self.assertIn("INCA033989", terms)
        self.assertLessEqual(len(terms), 4)

    def test_build_target_regex_matches_mut_variants_without_false_prefix(self) -> None:
        rx = target_api._build_target_regex("CALR", "calreticulin", ["ERp60", "CRT"])
        self.assertIsNotNone(rx.search("Anti-mutCALR Monoclonal Antibody"))
        self.assertIsNotNone(rx.search("Anti-CALRmut Antibody INCA035784"))
        self.assertIsNotNone(rx.search("CALR Inhibitor"))
        self.assertIsNone(rx.search("CALRETININ modulator"))

    def test_classify_death_tags_covers_clinical_cemetery_categories(self) -> None:
        self.assertEqual(target_api.classify_death_tags(""), ["unspecified"])
        self.assertIn("safety", target_api.classify_death_tags("Terminated due to dose-limiting thrombocytopenia and DLT"))
        self.assertIn("futility", target_api.classify_death_tags("Stopped for futility at interim analysis; did not meet primary endpoint"))
        self.assertIn("business", target_api.classify_death_tags("Sponsor strategic portfolio reprioritization"))
        self.assertIn("enrollment_fail", target_api.classify_death_tags("Low accrual and slow enrollment"))

    def test_parse_ctgov_study_marks_graveyard_trials(self) -> None:
        raw_study = {
            "protocolSection": {
                "identificationModule": {"nctId": "NCT04472598", "briefTitle": "Navitoclax + Ruxolitinib in MF"},
                "statusModule": {
                    "overallStatus": "TERMINATED",
                    "whyStopped": "Lack of efficacy on symptom score and safety concerns",
                },
                "designModule": {"phases": ["PHASE3"], "enrollmentInfo": {"count": 252}},
                "sponsorCollaboratorsModule": {"leadSponsor": {"name": "AbbVie"}},
                "conditionsModule": {"conditions": ["Myelofibrosis"]},
                "armsInterventionsModule": {
                    "interventions": [{"type": "DRUG", "name": "Navitoclax"}],
                    "armGroups": [{"label": "Combo", "type": "EXPERIMENTAL"}],
                },
                "outcomesModule": {"primaryOutcomes": [{"measure": "SVR35 at Week 24"}]},
            },
            "resultsSection": {"participantFlowModule": {}},
        }
        parsed = target_api._parse_ctgov_study(raw_study, matched_by="Navitoclax")
        self.assertEqual(parsed["nct"], "NCT04472598")
        self.assertEqual(parsed["status"], "TERMINATED")
        self.assertIn("futility", parsed["death_tags"])
        self.assertIn("safety", parsed["death_tags"])
        self.assertTrue(parsed["has_results"])

    def test_lookup_local_soc_with_temp_guideline_bundle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            gdir = Path(tmp)
            sample = {
                "meta": {"guideline": "NCCN Kidney Cancer", "version": "2.2027", "version_date": "2026-09"},
                "rows": [
                    {
                        "rec_id": "KID-1",
                        "page_code": "KID-3",
                        "regimen_clean": "Pembrolizumab + Axitinib",
                        "preference": "Preferred",
                        "nccn_category": "1",
                        "biomarker": "Clear cell",
                        "key_trials": "KEYNOTE-426",
                        "population_facets": {
                            "atomic_threads": [{"label": "晚期一线 (1L)"}],
                            "sub_indication": "ccRCC",
                            "histology": "Clear cell",
                        },
                    }
                ],
            }
            (gdir / "kidney_best.json").write_text(json.dumps(sample, ensure_ascii=False), encoding="utf-8")

            hit = target_api.lookup_local_soc("肾癌", guideline_dir=gdir)
            self.assertTrue(hit["matched"])
            self.assertEqual(hit["guidelines"][0]["guideline"], "NCCN Kidney Cancer")
            self.assertIn("晚期一线 (1L)", hit["guidelines"][0]["threads"])

            miss = target_api.lookup_local_soc("myelofibrosis", guideline_dir=gdir)
            self.assertFalse(miss["matched"])
            self.assertIn("kidney_best", miss["available_local_guidelines"])

    def test_fetch_target_molecules_merges_three_sources_without_duplicates(self) -> None:
        fake_profile = {
            "ensembl_id": "ENSG00000179218",
            "approved_symbol": "CALR",
            "approved_name": "calreticulin",
            "synonyms": ["CRT", "ERp60"],
            "_ot_candidate_rows": [
                {
                    "maxClinicalStage": "PHASE_1",
                    "drug": {
                        "id": "CHEMBL999",
                        "name": "INCA-033989",
                        "drugType": "Antibody",
                        "synonyms": [{"label": "INCA033989"}],
                        "tradeNames": [],
                    },
                }
            ],
        }
        fake_ncit = [
            {
                "ncit_code": "C200138",
                "preferred_name": "Anti-mutCALR Monoclonal Antibody INCA033989",
                "raw_synonyms": ["INCA033989", "INCA-033989"],
                "source": "https://ncithesaurus.nci.nih.gov/C200138",
            },
            {
                "ncit_code": "C204968",
                "preferred_name": "JNJ-88549968",
                "raw_synonyms": ["JNJ-88549968", "JNJ 88549968"],
                "source": "https://ncithesaurus.nci.nih.gov/C204968",
            },
        ]
        with patch.object(target_api, "_fetch_ncit_molecules", return_value=fake_ncit), patch.object(
            target_api, "_fetch_chembl_molecules", return_value=[]
        ):
            res = target_api.fetch_target_molecules("CALR", profile_cache=fake_profile)
        self.assertEqual(res["molecule_count"], 2)
        inca = next(m for m in res["molecules"] if "INCA033989" in m["aliases"])
        self.assertEqual(sorted(inca["discovered_by"]), ["nci_thesaurus", "open_targets"])


if __name__ == "__main__":
    unittest.main()
