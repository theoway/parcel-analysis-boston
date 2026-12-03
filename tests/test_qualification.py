"""Lane qualification. Only zones and use codes listed in settings.yml qualify."""

from __future__ import annotations

import unittest

import helpers
from scoring_pipeline import ScoringPipeline

R2_ZONES = ["R2", "2F", "2F-3000", "2F-4000", "2F-6000", "2F-7000"]
MFR_ZONES = [
    "MFR",
    "MFR/LS",
    "3F-4000",
    "3F-5000",
    "3F-6000",
    "3F-7000",
    "3F-D-3000",
    "3F-D-4000",
]
F3D_ZONES = ["3F-D-2000", "3F-D_2000"]
EB_ZONES = ["EBR-3", "EBR-4"]
R2_USES = [
    "RESIDENTIAL LAND",
    "RES LAND (Secondary)",
    "SINGLE FAM DWELLING",
    "TWO-FAM DWELLING",
]
MFR_USES = R2_USES + ["THREE-FAM DWELLING"]
OMITTED_ZONES = ["1F-6000", "1F-4000", "1F", "2F-5000", "NS-1", ""]


class QualificationTests(unittest.TestCase):
    def setUp(self):
        self.pipe = helpers.load_pipeline()

    def lane(self, zone, lu, land=8000):
        return self.pipe.qualify_lane(zone, lu, land)

    def test_r1_allows_only_r1_uses(self):
        for lu in (
            "RESIDENTIAL LAND",
            "RES LAND (Secondary)",
            "SINGLE FAM DWELLING",
        ):
            with self.subTest(lu=lu):
                self.assertEqual(self.lane("R1", lu, 5000), "R1")
        self.assertIsNone(self.lane("R1", "TWO-FAM DWELLING", 5000))
        self.assertIsNone(self.lane("R1", "THREE-FAM DWELLING", 5000))

    def test_every_r2_zone_accepts_every_r2_use(self):
        for zone in R2_ZONES:
            for lu in R2_USES:
                with self.subTest(zone=zone, lu=lu):
                    self.assertEqual(self.lane(zone, lu, 5000), "R2")

    def test_r2_rejects_three_family(self):
        for zone in R2_ZONES:
            with self.subTest(zone=zone):
                self.assertIsNone(self.lane(zone, "THREE-FAM DWELLING", 8000))

    def test_every_mfr_zone_accepts_three_family_and_smaller(self):
        for zone in MFR_ZONES:
            for lu in MFR_USES:
                with self.subTest(zone=zone, lu=lu):
                    self.assertEqual(self.lane(zone, lu, 5000), "MFR")

    def test_3f_d_2000_needs_the_minimum_lot(self):
        minimum = self.pipe.thr["f3d2000_min_lot_sf"]
        self.assertEqual(minimum, 4000)
        for zone in F3D_ZONES:
            for lu in MFR_USES:
                with self.subTest(zone=zone, lu=lu, land=minimum):
                    self.assertEqual(self.lane(zone, lu, minimum), "3F-D-2000")
                with self.subTest(zone=zone, lu=lu, land=minimum - 1):
                    self.assertIsNone(self.lane(zone, lu, minimum - 1))
            with self.subTest(zone=zone):
                self.assertIsNone(self.lane(zone, "SINGLE FAM DWELLING", None))

    def test_east_boston_dwelling_qualifies_and_vacant_does_not(self):
        self.assertFalse(self.pipe.cfg.eb_allow_vacant)
        for zone in EB_ZONES:
            self.assertEqual(self.lane(zone, "SINGLE FAM DWELLING", 3000), "EB3_EB4")
            self.assertEqual(self.lane(zone, "TWO-FAM DWELLING", 3000), "EB3_EB4")
            self.assertIsNone(self.lane(zone, "THREE-FAM DWELLING", 8000))
            self.assertIsNone(self.lane(zone, "RESIDENTIAL LAND", 8000))
            self.assertIsNone(self.lane(zone, "RES LAND (Secondary)", 8000))

    def test_east_boston_vacant_qualifies_when_the_toggle_is_on(self):
        self.pipe.cfg.thresholds["eb_allow_vacant"] = True
        self.assertTrue(self.pipe.cfg.eb_allow_vacant)
        for zone in EB_ZONES:
            self.assertEqual(self.lane(zone, "RESIDENTIAL LAND", 2000), "EB3_EB4")
            self.assertEqual(
                self.lane(zone, "RES LAND (Secondary)", 2000),
                "EB3_EB4",
            )

    def test_omitted_zones_never_qualify(self):
        for zone in OMITTED_ZONES:
            with self.subTest(zone=zone or "<blank>"):
                self.assertIsNone(self.lane(zone, "SINGLE FAM DWELLING", 20000))
                self.assertIsNone(self.lane(zone, "THREE-FAM DWELLING", 20000))

    def test_global_exclusions_block_an_otherwise_valid_zone(self):
        for lu in ("COMMERCIAL LAND", "INDUSTRIAL LAND", "RES LAND (Unusable)"):
            with self.subTest(lu=lu):
                self.assertIsNone(self.lane("R1", lu, 20000))
                self.assertIsNone(self.lane("R2", lu, 20000))
                self.assertIsNone(self.lane("MFR", lu, 20000))
                self.assertIsNone(self.lane("EBR-3", lu, 20000))

    def test_large_lot_replaces_r2_mfr_and_3f_d_2000(self):
        cutoff = self.pipe.thr["large_lot_sf"]
        self.assertEqual(cutoff, 10000)
        self.assertEqual(
            self.lane("R2", "SINGLE FAM DWELLING", cutoff + 1),
            "LARGE_LOT",
        )
        self.assertEqual(
            self.lane("3F-6000", "THREE-FAM DWELLING", 25000),
            "LARGE_LOT",
        )
        self.assertEqual(
            self.lane("3F-D-2000", "TWO-FAM DWELLING", 15000),
            "LARGE_LOT",
        )
        # The cutoff is strict. A lot equal to the threshold stays on its lane.
        self.assertEqual(self.lane("R2", "TWO-FAM DWELLING", cutoff), "R2")
        self.assertEqual(self.lane("MFR", "SINGLE FAM DWELLING", cutoff), "MFR")

    def test_r1_and_east_boston_do_not_become_large_lot(self):
        self.assertEqual(self.lane("R1", "SINGLE FAM DWELLING", 50000), "R1")
        self.assertEqual(self.lane("EBR-4", "SINGLE FAM DWELLING", 50000), "EB3_EB4")

    def test_mixed_use_requires_a_structural_zone(self):
        for zone in ("R1", "R2", "MFR", "3F-6000", "EBR-3"):
            for lu in ("RES /COMMERCIAL USE", "MULTIPLE BLDGS/1 LOT"):
                with self.subTest(zone=zone, lu=lu):
                    self.assertEqual(self.lane(zone, lu, 5000), "MIXED_USE")
        self.assertIsNone(self.lane("1F-6000", "RES /COMMERCIAL USE", 9000))
        self.assertIsNone(self.lane("2F-5000", "MULTIPLE BLDGS/1 LOT", 9000))
        self.assertIsNone(self.lane("", "RES /COMMERCIAL USE", 9000))

    def test_mixed_use_on_3f_d_2000_still_needs_the_minimum_lot(self):
        self.assertIsNone(self.lane("3F-D-2000", "RES /COMMERCIAL USE", 1000))
        self.assertEqual(
            self.lane("3F-D-2000", "RES /COMMERCIAL USE", 4000),
            "MIXED_USE",
        )
        self.assertEqual(
            self.lane("3F-D_2000", "MULTIPLE BLDGS/1 LOT", 8000),
            "MIXED_USE",
        )

    def test_unknown_use_on_a_known_zone_fails(self):
        self.assertIsNone(self.lane("R2", "CONDO", 8000))
        self.assertIsNone(self.lane("MFR", "APARTMENT", 8000))
        self.assertIsNone(self.lane("R1", "", 8000))

    def test_mfr_family_helper_follows_the_lane_list(self):
        for zone in MFR_ZONES:
            self.assertTrue(self.pipe.is_mfr_family_zone(zone))
        for zone in ("R1", "R2", "2F-5000", "EBR-3", "3F-D-2000", "3F-D_2000"):
            self.assertFalse(self.pipe.is_mfr_family_zone(zone), zone)

    def test_mfr_family_falls_back_when_the_lane_lists_no_zones(self):
        self.pipe.cfg.lanes = {
            **self.pipe.cfg.lanes,
            "MFR": {"zones": [], "lu_desc": []},
        }
        self.assertTrue(self.pipe.is_mfr_family_zone("MFR"))
        self.assertTrue(self.pipe.is_mfr_family_zone("MFR/LS"))
        self.assertTrue(self.pipe.is_mfr_family_zone("3F-6000"))
        self.assertFalse(self.pipe.is_mfr_family_zone("3F-D-2000"))
        self.assertFalse(self.pipe.is_mfr_family_zone("R2"))

    def test_first_structural_lane_wins_when_a_zone_is_listed_twice(self):
        lanes = {k: dict(v) for k, v in self.pipe.cfg.lanes.items()}
        r2 = dict(lanes["R2"])
        r2["zones"] = list(r2["zones"]) + ["R1"]
        lanes["R2"] = r2
        self.pipe.cfg.lanes = lanes
        # R1 is checked before R2, and SINGLE FAM is on the R1 list.
        self.assertEqual(self.lane("R1", "SINGLE FAM DWELLING", 5000), "R1")

    def test_collect_qualifying_zones_always_includes_east_boston(self):
        zones = self.pipe.collect_qualifying_zones()
        self.assertEqual(zones, sorted(zones))
        self.assertIn("EBR-3", zones)
        self.assertIn("EBR-4", zones)
        self.assertIn("R1", zones)
        self.assertNotIn("2F-5000", zones)

    def test_large_lot_is_not_applied_when_the_lane_list_omits_the_zone(self):
        lanes = {k: dict(v) for k, v in self.pipe.cfg.lanes.items()}
        lanes["LARGE_LOT"] = {"zones": ["MFR"], "lu_desc": []}
        self.pipe.cfg.lanes = lanes
        self.assertEqual(self.lane("R2", "SINGLE FAM DWELLING", 20000), "R2")
        self.assertEqual(self.lane("MFR", "SINGLE FAM DWELLING", 20000), "LARGE_LOT")


class QualificationFromEditedYamlTests(unittest.TestCase):
    def test_dropping_r1_from_yaml_drops_the_lane(self):
        import tempfile
        from pathlib import Path

        import yaml

        directory = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(directory))
        raw = helpers.load_config().raw
        payload = {k: v for k, v in raw.items() if k != "_settings_path"}
        payload["qualification"]["lanes"].pop("R1", None)
        path = directory / "settings.yml"
        path.write_text(yaml.safe_dump(payload), encoding="utf-8")
        pipe = ScoringPipeline(helpers.load_config(path))
        self.assertIsNone(pipe.qualify_lane("R1", "SINGLE FAM DWELLING", 9000))
        self.assertEqual(
            pipe.qualify_lane("R2", "TWO-FAM DWELLING", 5000),
            "R2",
        )
        self.assertNotIn("R1", pipe.cfg.structural_lane_ids())


if __name__ == "__main__":
    unittest.main()
