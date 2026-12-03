"""settings.yml is the source of truth for thresholds, lanes, and lookups."""

from __future__ import annotations

import unittest
from pathlib import Path
from textwrap import dedent

import yaml

import helpers
from pipeline_config import (
    DEFAULT_SETTINGS_PATH,
    REPO_ROOT,
    PipelineConfig,
    load_settings,
    load_yaml,
)
from settings_loader import (
    all_included_zones,
    lane_config,
    load_current_use_map,
    load_global_exclusions,
    load_owner_keywords,
    load_suffix_map,
    mixed_use_lu,
    resolve_paths,
    structural_lane_ids,
    target_cities,
    thresholds_from_settings,
    vacant_lu,
)


class RealSettingsTests(unittest.TestCase):
    def setUp(self):
        self.cfg = helpers.load_config()

    def test_default_path_points_at_the_repo_yaml(self):
        self.assertEqual(DEFAULT_SETTINGS_PATH, helpers.SETTINGS_PATH)
        self.assertEqual(self.cfg.settings_path, helpers.SETTINGS_PATH)
        self.assertTrue(self.cfg.settings_path.is_file())

    def test_repo_root_is_the_project_directory(self):
        self.assertEqual(REPO_ROOT, helpers.ROOT)
        self.assertTrue((REPO_ROOT / "src" / "scoring_pipeline.py").is_file())

    def test_threshold_numbers_match_the_checked_in_policy(self):
        thr = self.cfg.thresholds
        self.assertEqual(thr["promote_lot_sf"], 8000)
        self.assertEqual(thr["promote_mfr_lot_sf"], 6000)
        self.assertEqual(thr["promote_ratio"], 4.0)
        self.assertEqual(thr["demote_small_lot_sf"], 4000)
        self.assertEqual(thr["large_lot_sf"], 10000)
        self.assertEqual(thr["f3d2000_min_lot_sf"], 4000)
        self.assertEqual(thr["hold_bump_years"], 20)
        self.assertEqual(thr["investor_recent_months"], 24)
        self.assertEqual(thr["non_market_price_max"], 1000)
        self.assertEqual(thr["non_market_assessed_pct"], 0.25)
        self.assertEqual(thr["adjacent_house_number_delta"], 10)
        self.assertEqual(thr["reference_year"], 2026)

    def test_east_boston_vacant_toggle_is_off(self):
        self.assertFalse(self.cfg.eb_allow_vacant)
        self.assertFalse(self.cfg.thresholds["eb_allow_vacant"])

    def test_target_cities(self):
        self.assertEqual(
            self.cfg.cities,
            (
                "DORCHESTER",
                "ROXBURY",
                "MATTAPAN",
                "ROSLINDALE",
                "HYDE PARK",
                "EAST BOSTON",
            ),
        )

    def test_paths_resolve_under_the_repo(self):
        self.assertEqual(self.cfg.data_dir, helpers.ROOT / "data")
        self.assertEqual(self.cfg.outputs_dir, helpers.ROOT / "outputs")
        self.assertEqual(self.cfg.config_dir, helpers.ROOT / "config")

    def test_vacant_and_mixed_use_sets(self):
        self.assertEqual(
            self.cfg.vacant_lu,
            frozenset({"RESIDENTIAL LAND", "RES LAND (Secondary)"}),
        )
        self.assertEqual(
            self.cfg.mixed_use_lu,
            frozenset({"RES /COMMERCIAL USE", "MULTIPLE BLDGS/1 LOT"}),
        )

    def test_global_exclusions(self):
        self.assertIn("RES LAND (Unusable)", self.cfg.global_exclude_lu)
        self.assertIn("COMMERCIAL LAND", self.cfg.global_exclude_lu)
        self.assertIn("INDUSTRIAL LAND", self.cfg.global_exclude_lu)

    def test_structural_lane_order(self):
        self.assertEqual(
            self.cfg.structural_lane_ids(),
            ["R1", "R2", "MFR", "3F-D-2000", "EB3_EB4"],
        )

    def test_included_zones_omit_one_family_and_2f_5000(self):
        zones = self.cfg.all_included_zones()
        self.assertIn("R1", zones)
        self.assertIn("R2", zones)
        self.assertIn("3F-6000", zones)
        self.assertIn("3F-D-2000", zones)
        self.assertIn("EBR-3", zones)
        self.assertIn("EBR-4", zones)
        self.assertNotIn("2F-5000", zones)
        self.assertFalse(any(z.startswith("1F") for z in zones))
        # Mixed-use does not contribute its own zone list.
        self.assertNotIn("MIXED_USE", zones)

    def test_use_labels(self):
        labels = self.cfg.current_use_labels
        self.assertEqual(labels["SINGLE FAM DWELLING"], "Single-family")
        self.assertEqual(labels["TWO-FAM DWELLING"], "Two-family")
        self.assertEqual(labels["THREE-FAM DWELLING"], "Three-family")
        self.assertEqual(labels["RESIDENTIAL LAND"], "Vacant land")
        self.assertEqual(labels["RES LAND (Secondary)"], "Vacant land")

    def test_owner_keywords_keep_type_keyword_and_match(self):
        self.assertGreater(len(self.cfg.owner_keywords), 40)
        types = {row[0] for row in self.cfg.owner_keywords}
        self.assertEqual(types, {"Institutional", "Trust-Estate", "Investor"})
        for owner_type, keyword, match in self.cfg.owner_keywords:
            self.assertTrue(owner_type)
            self.assertEqual(keyword, keyword.upper())
            self.assertIn(match, {"contains", "word"})

    def test_suffix_map_maps_aliases_onto_canonical_tokens(self):
        sm = self.cfg.suffix_map
        self.assertEqual(sm["STREET"], "ST")
        self.assertEqual(sm["AVENUE"], "AVE")
        self.assertEqual(sm["AV"], "AVE")
        self.assertEqual(sm["ST"], "ST")
        self.assertEqual(sm["ROAD"], "RD")
        # TE is listed after TER and both claim TERRACE, so the later row wins.
        self.assertEqual(sm["TER"], "TER")
        self.assertEqual(sm["TE"], "TE")
        self.assertEqual(sm["TERRACE"], "TE")

    def test_raw_settings_record_the_path(self):
        self.assertEqual(self.cfg.raw["_settings_path"], str(helpers.SETTINGS_PATH))
        self.assertIn("qualification", self.cfg.raw)
        self.assertIn("lookups", self.cfg.raw)


class SettingsLoaderShimTests(unittest.TestCase):
    def test_load_settings_and_thresholds_round_trip(self):
        raw = load_settings()
        self.assertEqual(raw["_settings_path"], str(helpers.SETTINGS_PATH))
        thr = thresholds_from_settings(raw)
        self.assertEqual(thr["promote_lot_sf"], 8000)
        self.assertFalse(thr["eb_allow_vacant"])

    def test_target_and_lane_helpers_read_the_mapping(self):
        raw = load_settings()
        self.assertIn("DORCHESTER", target_cities(raw))
        self.assertIn("RESIDENTIAL LAND", vacant_lu(raw))
        self.assertIn("RES /COMMERCIAL USE", mixed_use_lu(raw))
        lanes = lane_config(raw)
        self.assertIn("R2", lanes)
        self.assertIn("R2", lanes["R2"]["zones"])
        self.assertIn("R1", all_included_zones(raw))
        self.assertEqual(
            structural_lane_ids(raw),
            ["R1", "R2", "MFR", "3F-D-2000", "EB3_EB4"],
        )

    def test_resolve_paths(self):
        paths = resolve_paths(load_settings())
        self.assertEqual(paths["repo_root"], helpers.ROOT)
        self.assertEqual(paths["data_dir"], helpers.ROOT / "data")
        self.assertEqual(paths["outputs_dir"], helpers.ROOT / "outputs")
        self.assertEqual(paths["config_dir"], helpers.ROOT / "config")
        self.assertEqual(paths["settings_path"], helpers.SETTINGS_PATH)

    def test_lookup_loaders_ignore_the_legacy_directory_argument(self):
        # Keywords, suffixes, labels, and exclusions moved into settings.yml.
        # The config_dir argument remains so older call sites still import.
        legacy = helpers.ROOT / "config" / "legacy"
        self.assertTrue(load_owner_keywords(legacy))
        self.assertEqual(load_suffix_map(legacy)["AV"], "AVE")
        self.assertEqual(
            load_current_use_map(legacy)["TWO-FAM DWELLING"],
            "Two-family",
        )
        self.assertIn("INDUSTRIAL LAND", load_global_exclusions(legacy))

    def test_load_yaml_rejects_a_non_mapping(self):
        path = Path(self._tmp()) / "bad.yml"
        path.write_text("- just\n- a\n- list\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            load_yaml(path)

    def test_pipeline_config_rejects_a_non_mapping(self):
        path = Path(self._tmp()) / "num.yml"
        path.write_text("42\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            PipelineConfig.load(path)

    def test_empty_file_loads_as_an_empty_policy(self):
        path = Path(self._tmp()) / "empty.yml"
        path.write_text("", encoding="utf-8")
        cfg = PipelineConfig.load(path)
        self.assertEqual(cfg.cities, ())
        self.assertEqual(cfg.lanes, {})
        self.assertEqual(cfg.owner_keywords, [])
        self.assertFalse(cfg.eb_allow_vacant)
        self.assertEqual(cfg.structural_lane_ids(), [])
        self.assertEqual(cfg.all_included_zones(), set())

    def _tmp(self) -> str:
        import tempfile

        directory = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(directory))
        return directory


class EditedSettingsTests(unittest.TestCase):
    def _write(self, text: str) -> Path:
        import tempfile

        directory = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(directory))
        path = directory / "settings.yml"
        path.write_text(dedent(text), encoding="utf-8")
        return path

    def test_toggle_and_custom_lane_come_from_the_file(self):
        path = self._write(
            """
            toggles:
              eb_allow_vacant: true
            thresholds:
              promote_lot_sf: 100
              f3d2000_min_lot_sf: 50
              large_lot_sf: 999
            targets:
              cities: [ROXBURY]
            qualification:
              vacant_lu: [RESIDENTIAL LAND]
              mixed_use_lu: []
              lanes:
                R2:
                  zones: [R2, CUSTOM-Z]
                  lu_desc: [SINGLE FAM DWELLING]
            paths:
              data_dir: data
              outputs_dir: outputs
              config_dir: config
            lookups:
              owner_keywords:
                - owner_type: Investor
                  keyword: llc
                  match_type: contains
                - owner_type: ""
                  keyword: SKIPME
                  match_type: contains
              address_suffixes:
                - canonical: ST
                  aliases: [STREET, ""]
                - canonical: ""
                  aliases: [NOPE]
              current_use_labels:
                SINGLE FAM DWELLING: House
              global_lu_exclusions: [FACTORY]
            """
        )
        cfg = PipelineConfig.load(path)
        self.assertTrue(cfg.eb_allow_vacant)
        self.assertEqual(cfg.thresholds["promote_lot_sf"], 100)
        self.assertEqual(cfg.cities, ("ROXBURY",))
        self.assertEqual(cfg.lanes["R2"]["zones"], ["R2", "CUSTOM-Z"])
        self.assertEqual(cfg.owner_keywords, [("Investor", "LLC", "contains")])
        self.assertEqual(cfg.suffix_map["STREET"], "ST")
        self.assertNotIn("", cfg.suffix_map)
        self.assertEqual(cfg.current_use_labels["SINGLE FAM DWELLING"], "House")
        self.assertEqual(cfg.global_exclude_lu, frozenset({"FACTORY"}))
        pipe = __import__("scoring_pipeline").ScoringPipeline(cfg)
        self.assertEqual(
            pipe.qualify_lane("CUSTOM-Z", "SINGLE FAM DWELLING", 10),
            "R2",
        )
        self.assertIsNone(pipe.qualify_lane("R1", "SINGLE FAM DWELLING", 10))

    def test_absolute_data_path_is_not_joined_onto_the_repo(self):
        import tempfile

        data = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(data))
        path = self._write(
            f"""
            paths:
              data_dir: "{data}"
              outputs_dir: "{data / "out"}"
            """
        )
        cfg = PipelineConfig.load(path)
        self.assertEqual(cfg.data_dir, data)
        self.assertEqual(cfg.outputs_dir, data / "out")

    def test_loader_helpers_on_a_partial_mapping(self):
        raw = {"targets": {"cities": ["ROXBURY"]}, "qualification": {}}
        self.assertEqual(target_cities(raw), ("ROXBURY",))
        self.assertEqual(vacant_lu(raw), frozenset())
        self.assertEqual(mixed_use_lu(raw), frozenset())
        self.assertEqual(lane_config(raw), {})
        self.assertEqual(target_cities({}), ())

    def test_round_trip_dump_preserves_lane_membership(self):
        import tempfile

        directory = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(directory))
        original = helpers.load_config()
        dumped = directory / "settings.yml"
        payload = dict(original.raw)
        payload.pop("_settings_path", None)
        dumped.write_text(yaml.safe_dump(payload), encoding="utf-8")
        again = PipelineConfig.load(dumped)
        self.assertEqual(again.all_included_zones(), original.all_included_zones())
        self.assertEqual(again.cities, original.cities)
        self.assertEqual(again.eb_allow_vacant, original.eb_allow_vacant)
        self.assertEqual(
            again.thresholds["promote_lot_sf"],
            original.thresholds["promote_lot_sf"],
        )


if __name__ == "__main__":
    unittest.main()
