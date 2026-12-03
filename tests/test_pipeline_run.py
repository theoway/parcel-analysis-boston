"""Offline scoring runs: tier files, the mock fixture, and cached rescore.

Nothing in this module contacts the Boston feature services. Downloads are
replaced with local polygons, and owner/sales HTTP is stubbed.
"""

from __future__ import annotations

import csv
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import helpers
from owners import OWNERS_CACHE_NAME, OwnerEnricher
from scoring_pipeline import (
    DELIVERY_COLUMNS,
    OUTPUT_COLUMNS,
    ScoringPipeline,
    write_csv,
)


class Response:
    def __init__(self, payload):
        self.payload = payload

    def read(self):
        return json.dumps(self.payload).encode()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def read_csv(path: Path):
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


class RunTieringTests(unittest.TestCase):
    def _run(self, parcels, zones, sales, outputs: Path, dedupe=False):
        cfg = helpers.load_config()
        cfg.outputs_dir = outputs
        pipe = ScoringPipeline(cfg)
        pipe.owners.fetch = lambda parcel_ids: {}
        run = outputs / "run"
        cache = run / "cache"
        cache.mkdir(parents=True)
        manifest = pipe.run_tiering(
            run_dir=run,
            cache_dir=cache,
            parcels=parcels,
            zone_by_pid=zones,
            sales_map=sales,
            reuse_note="",
            do_dedupe=dedupe,
        )
        return manifest, run

    def test_tiers_exclusion_multi_property_bulk_sale_and_sort(self):
        parcels = [
            helpers.feature(
                "A-ROX",
                CITY="ROXBURY",
                OWNER="JANE DOE",
                LAND_SF=12000,
                FULL_ADDRESS="5 CEDAR ST, ROXBURY, MA 02119",
                MAIL_STREET_ADDRESS="PO BOX 15",
            ),
            helpers.feature(
                "A-DOR",
                CITY="DORCHESTER",
                OWNER="JANE DOE",
                LAND_SF=9000,
                FULL_ADDRESS="10 OAK ST, DORCHESTER, MA 02124",
                MAIL_STREET_ADDRESS="99 PINE AVE",
            ),
            helpers.feature(
                "B-OCC",
                CITY="DORCHESTER",
                OWNER="JOHN SMITH",
                LAND_SF=5500,
                GROSS_AREA=4000,
                FULL_ADDRESS="20 ELM ST, DORCHESTER, MA 02124",
                MAIL_STREET_ADDRESS="20 ELM STREET",
            ),
            helpers.feature(
                "C-SMALL",
                CITY="MATTAPAN",
                OWNER="MARY PARK",
                LAND_SF=2500,
                GROSS_AREA=1800,
                FULL_ADDRESS="3 ASH ST, MATTAPAN, MA 02126",
                MAIL_STREET_ADDRESS="PO BOX 4",
            ),
            helpers.feature(
                "EXCL",
                CITY="DORCHESTER",
                OWNER="CITY OF BOSTON",
                LAND_SF=9000,
            ),
            helpers.feature(
                "NOZONE",
                CITY="HYDE PARK",
                OWNER="NO ZONE",
                LAND_SF=20000,
            ),
        ]
        zones = {feat["properties"]["MAP_PAR_ID"]: ("R2", "Dorchester Neighborhood") for feat in parcels}
        zones["NOZONE"] = (None, None)
        sale = {"latest_sales_date": "2015-06-01", "latest_sales_price": 250000}
        sales = {
            "A-ROX": dict(sale),
            "A-DOR": dict(sale),
            "B-OCC": {"latest_sales_date": "2022-06-01", "latest_sales_price": 180000},
            "C-SMALL": {"latest_sales_date": "2019-01-01", "latest_sales_price": 90000},
            "EXCL": {"latest_sales_date": "2010-01-01", "latest_sales_price": 10},
        }
        with TemporaryDirectory() as tmp:
            manifest, run = self._run(parcels, zones, sales, Path(tmp), dedupe=True)
            counts = manifest["counts"]
            self.assertEqual(counts["input_parcels"], 6)
            self.assertEqual(counts["qualified"], 5)
            self.assertEqual(counts["excluded_institutional"], 1)
            self.assertEqual(counts["tier_a"], 2)
            self.assertEqual(counts["tier_b"], 1)
            self.assertEqual(counts["tier_c"], 1)
            self.assertEqual(counts["a_gate_caps"], 0)
            self.assertTrue((run / "cache" / "settings_used.yml").is_file())
            self.assertEqual(
                json.loads((run / "cache" / "run_manifest.json").read_text(encoding="utf-8"))[
                    "counts"
                ],
                counts,
            )

            tier_a = read_csv(run / "tier_a.csv")
            self.assertEqual([row["parcel_id"] for row in tier_a], ["A-DOR", "A-ROX"])
            self.assertEqual(tier_a[0]["rule_lane"], "R2")
            self.assertEqual(tier_a[1]["rule_lane"], "LARGE_LOT")
            self.assertEqual(tier_a[0]["multi_property_flag"], "Y")
            self.assertEqual(tier_a[1]["multi_property_flag"], "Y")
            self.assertEqual(
                tier_a[0]["last_sale_price_display"],
                "combined: $250,000 (2 parcels)",
            )
            self.assertEqual(tier_a[0]["owner_mailing_different"], "Y")
            self.assertEqual(tier_a[0]["current_use"], "Single-family")
            self.assertIn("PROMOTE_A:", tier_a[0]["tier_reasons"])

            tier_b = read_csv(run / "tier_b.csv")
            self.assertEqual(tier_b[0]["parcel_id"], "B-OCC")
            self.assertEqual(tier_b[0]["owner_mailing_different"], "N")
            self.assertEqual(tier_b[0]["multi_property_flag"], "N")
            self.assertEqual(tier_b[0]["last_sale_price_display"], "180,000")
            self.assertIn("owner_occupied", tier_b[0]["tier_reasons"])

            tier_c = read_csv(run / "tier_c.csv")
            self.assertEqual(tier_c[0]["parcel_id"], "C-SMALL")
            self.assertIn("SMALL_LOT", tier_c[0]["tier_reasons"])
            self.assertEqual(tier_c[0]["neighborhood"], "MATTAPAN")

            excluded = read_csv(run / "excluded.csv")
            self.assertEqual(excluded[0]["parcel_id"], "EXCL")
            self.assertEqual(excluded[0]["owner_type"], "Institutional")
            self.assertEqual(excluded[0]["flags"], "institutional_owner")
            self.assertIn("EXCL:institutional", excluded[0]["tier_reasons"])
            self.assertEqual(excluded[0]["last_sale_price_display"], "10")

            delivery = read_csv(run / "output_tier_a.csv")
            self.assertEqual(list(delivery[0].keys()), DELIVERY_COLUMNS)
            self.assertIn("properties.boston.gov", delivery[0]["Verified"])

            pool = read_csv(run / "cache" / "02_qualified_pool.csv")
            self.assertEqual(len(pool), 5)
            scored = read_csv(run / "cache" / "04_tier_scored.csv")
            self.assertEqual(
                {row["parcel_id"] for row in scored},
                {"A-ROX", "A-DOR", "B-OCC", "C-SMALL"},
            )
            dedupe = json.loads(
                (run / "new_unique" / "dedupe_manifest.json").read_text(encoding="utf-8")
            )
            self.assertEqual(dedupe["new_counts"]["all_new"], 5)
            self.assertEqual(dedupe["baseline_parcel_ids"], 0)

    def test_enriched_owner_name_overrides_the_parcel_owner(self):
        parcels = [helpers.feature("100", OWNER="JANE DOE")]
        zones = {"100": ("R2", None)}
        with TemporaryDirectory() as tmp:
            outputs = Path(tmp)
            cfg = helpers.load_config()
            cfg.outputs_dir = outputs
            pipe = ScoringPipeline(cfg)
            pipe.owners.fetch = lambda parcel_ids: {"100": "CITY OF BOSTON"}
            run = outputs / "run"
            cache = run / "cache"
            cache.mkdir(parents=True)
            manifest = pipe.run_tiering(
                run_dir=run,
                cache_dir=cache,
                parcels=parcels,
                zone_by_pid=zones,
                sales_map={},
                reuse_note="test",
            )
            self.assertEqual(manifest["counts"]["excluded_institutional"], 1)
            self.assertEqual(manifest["counts"]["tier_a"], 0)
            excluded = read_csv(run / "excluded.csv")
            self.assertEqual(excluded[0]["owner_name"], "CITY OF BOSTON")
            self.assertEqual(manifest["reuse"], "test")

    def test_adjacent_mail_is_tier_c_and_marked_different(self):
        parcels = [
            helpers.feature(
                "ADJ",
                FULL_ADDRESS="10 OAK ST, DORCHESTER, MA 02124",
                MAIL_STREET_ADDRESS="16 OAK ST",
                LAND_SF=9000,
            )
        ]
        with TemporaryDirectory() as tmp:
            manifest, run = self._run(
                parcels,
                {"ADJ": ("R2", None)},
                {"ADJ": {"latest_sales_date": "2012-01-01", "latest_sales_price": 200000}},
                Path(tmp),
            )
            self.assertEqual(manifest["counts"]["tier_c"], 1)
            row = read_csv(run / "tier_c.csv")[0]
            self.assertEqual(row["owner_mailing_different"], "Y")
            self.assertIn("adjacent-lot", row["tier_reasons"])
            self.assertIn("adjacent-lot owner", row["flags"])

    def test_non_market_price_display_beats_a_bulk_label(self):
        parcels = [
            helpers.feature("1", OWNER="JANE DOE"),
            helpers.feature(
                "2",
                OWNER="JANE DOE",
                FULL_ADDRESS="30 PINE ST, DORCHESTER, MA 02122",
                MAIL_STREET_ADDRESS="PO BOX 2",
            ),
        ]
        sales = {
            "1": {"latest_sales_date": "2011-01-01", "latest_sales_price": 0},
            "2": {"latest_sales_date": "2011-01-01", "latest_sales_price": 0},
        }
        with TemporaryDirectory() as tmp:
            _manifest, run = self._run(
                parcels,
                {"1": ("R2", None), "2": ("R2", None)},
                sales,
                Path(tmp),
            )
            prices = {row["parcel_id"]: row["last_sale_price_display"] for row in read_csv(run / "tier_a.csv")}
            self.assertEqual(prices["1"], "non-market transfer")
            self.assertEqual(prices["2"], "non-market transfer")

    def test_epoch_sale_dates_are_formatted(self):
        parcels = [helpers.feature("1", LAND_SF=5000, GROSS_AREA=4000, MAIL_STREET_ADDRESS="10 OAK STREET")]
        sales = {"1": {"latest_sales_date": 1609459200000, "latest_sales_price": 220000}}
        with TemporaryDirectory() as tmp:
            _manifest, run = self._run(parcels, {"1": ("R1", None)}, sales, Path(tmp))
            row = read_csv(run / "tier_b.csv")[0]
            self.assertEqual(row["last_sale_date"], "2021-01-01")
            self.assertEqual(row["verified_zoning_subdistrict"], "R1")
            self.assertEqual(row["rule_lane"], "R1")


class CachedAndFullRunTests(unittest.TestCase):
    def test_cached_rescore_reuses_join_sales_and_owners(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            outputs = root / "outputs"
            prior = outputs / "prior"
            (prior / "cache").mkdir(parents=True)
            write_csv(
                prior / "cache" / "01_joined_parcels.csv",
                [
                    {"parcel_id": "100", "verified_zoning_subdistrict": "R2"},
                    {"parcel_id": "200", "verified_zoning_subdistrict": "3F-6000"},
                ],
            )
            write_csv(
                prior / "cache" / "04_tier_scored.csv",
                [
                    {
                        "parcel_id": "100",
                        "last_sale_date": "2014-02-02",
                        "last_sale_price_display": "300,000",
                    }
                ],
            )
            (prior / "cache" / "zoning_qualifying_subdistricts.json").write_text(
                "{}",
                encoding="utf-8",
            )
            OwnerEnricher.write_cache(
                prior / "cache" / OWNERS_CACHE_NAME,
                {"100": "JANE DOE", "200": "ACME LLC"},
                OUTPUT_COLUMNS,
            )
            cfg = helpers.load_config()
            cfg.outputs_dir = outputs
            pipe = ScoringPipeline(cfg)
            parcels = [
                helpers.feature("100", OWNER="SHOULD NOT WIN", LU_DESC="SINGLE FAM DWELLING", LAND_SF=9000),
                helpers.feature(
                    "200",
                    OWNER="SHOULD NOT WIN",
                    LU_DESC="THREE-FAM DWELLING",
                    LAND_SF=7000,
                    GROSS_AREA=3000,
                    MAIL_STREET_ADDRESS="10 OAK STREET",
                ),
            ]
            pipe.load_parcel_features = lambda cache_dir: parcels
            run = outputs / "rescore"
            cache = run / "cache"
            cache.mkdir(parents=True)
            with patch("owners.urllib.request.urlopen", side_effect=AssertionError("network")):
                manifest = pipe._run_cached(
                    run_dir=run,
                    cache_dir=cache,
                    prior_id="prior",
                    dedupe=False,
                    dedupe_against=None,
                    refresh_owners=False,
                )
            self.assertEqual(manifest["counts"]["qualified"], 2)
            self.assertEqual(manifest["counts"]["tier_a"], 1)
            self.assertEqual(manifest["counts"]["tier_b"], 1)
            self.assertIn("prior", manifest["reuse"])
            tier_a = read_csv(run / "tier_a.csv")
            self.assertEqual(tier_a[0]["parcel_id"], "100")
            self.assertEqual(tier_a[0]["owner_name"], "JANE DOE")
            self.assertEqual(tier_a[0]["last_sale_date"], "2014-02-02")
            self.assertEqual(tier_a[0]["last_sale_price_display"], "300,000")
            tier_b = read_csv(run / "tier_b.csv")
            self.assertEqual(tier_b[0]["owner_type"], "Investor")
            self.assertEqual(tier_b[0]["rule_lane"], "MFR")
            self.assertTrue((cache / "zoning_qualifying_subdistricts.json").is_file())
            self.assertTrue((cache / "01_joined_parcels.csv").is_file())

    def test_missing_join_cache_exits(self):
        with TemporaryDirectory() as tmp:
            cfg = helpers.load_config()
            cfg.outputs_dir = Path(tmp)
            pipe = ScoringPipeline(cfg)
            with self.assertRaises(SystemExit) as caught:
                pipe._run_cached(
                    run_dir=Path(tmp) / "run",
                    cache_dir=Path(tmp) / "run" / "cache",
                    prior_id="does-not-exist",
                    dedupe=False,
                    dedupe_against=None,
                    refresh_owners=False,
                )
            self.assertIn("Missing join cache", str(caught.exception))

    def test_full_run_with_stubbed_services(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = root / "data"
            data.mkdir()
            outputs = root / "outputs"
            features = [
                helpers.feature(
                    "A1",
                    geometry=helpers.square(0, 0, 0.01),
                    LAND_SF=9000,
                    OWNER="JANE DOE",
                    FULL_ADDRESS="10 OAK ST, DORCHESTER, MA 02124",
                    MAIL_STREET_ADDRESS="99 PINE AVE",
                ),
                helpers.feature(
                    "B1",
                    geometry=helpers.square(0.001, 0.001, 0.008),
                    LAND_SF=5200,
                    GROSS_AREA=4000,
                    OWNER="JOHN SMITH",
                    FULL_ADDRESS="20 ELM ST, DORCHESTER, MA 02124",
                    MAIL_STREET_ADDRESS="20 ELM STREET",
                ),
                helpers.feature(
                    "X1",
                    geometry=helpers.square(0, 0, 0.01),
                    OWNER="TRUNCATED",
                    LAND_SF=9000,
                ),
                helpers.feature("A1", OWNER="DUPLICATE"),
                helpers.feature("SKIP", CITY="BOSTON"),
                helpers.feature(
                    "OUT",
                    geometry=helpers.square(40, 40, 0.01),
                    LAND_SF=20000,
                ),
            ]
            (data / "01_local.json").write_text(
                json.dumps({"type": "FeatureCollection", "features": features}),
                encoding="utf-8",
            )
            cfg = helpers.load_config()
            cfg.data_dir = data
            cfg.outputs_dir = outputs
            pipe = ScoringPipeline(cfg)

            def fake_geo(url, where, **kwargs):
                if "Zoning" in url:
                    return [helpers.zoning_feature("R2", geometry=helpers.square(-1, -1, 3))]
                if "PROPERTY_ASSESSMENT" in url:
                    return []
                raise AssertionError(url)

            def fake_open(url, timeout=90):
                if "FeatureServer/11" in url:
                    return Response(
                        {
                            "features": [
                                {
                                    "attributes": {
                                        "parcel_id": "A1",
                                        "latest_sales_date": "2015-04-01",
                                        "latest_sales_price": 250000,
                                    }
                                },
                                {
                                    "attributes": {
                                        "parcel_id": "B1",
                                        "latest_sales_date": "2021-04-01",
                                        "latest_sales_price": 190000,
                                    }
                                },
                            ]
                        }
                    )
                if "FeatureServer/7" in url:
                    return Response(
                        {
                            "features": [
                                {
                                    "attributes": {
                                        "parcel_id": "X1",
                                        "fiscal_year": 2025,
                                        "quarter": 4,
                                        "seqno": 1,
                                        "owner_name": "CITY OF BOSTON",
                                    }
                                },
                                {
                                    "attributes": {
                                        "parcel_id": "A1",
                                        "fiscal_year": 2026,
                                        "quarter": 1,
                                        "seqno": 1,
                                        "owner_name": "JANE",
                                    }
                                },
                                {
                                    "attributes": {
                                        "parcel_id": "A1",
                                        "fiscal_year": 2026,
                                        "quarter": 1,
                                        "seqno": 2,
                                        "owner_name": "DOE",
                                    }
                                },
                            ]
                        }
                    )
                raise AssertionError(url)

            with patch("scoring_pipeline.fetch_geojson_features", side_effect=fake_geo), patch(
                "scoring_pipeline.urllib.request.urlopen", side_effect=fake_open
            ), patch("owners.urllib.request.urlopen", side_effect=fake_open):
                manifest = pipe.run(dedupe=True)

            counts = manifest["counts"]
            # Duplicate id and the Boston row are dropped. OUT has no zone overlap.
            self.assertEqual(counts["input_parcels"], 4)
            self.assertEqual(counts["qualified"], 3)
            self.assertEqual(counts["tier_a"], 1)
            self.assertEqual(counts["tier_b"], 1)
            self.assertEqual(counts["excluded_institutional"], 1)
            run = outputs / manifest["run_id"]
            self.assertTrue((run / "tier_a.csv").is_file())
            self.assertTrue((run / "output_tier_b.csv").is_file())
            self.assertTrue((run / "cache" / "01_joined_parcels.csv").is_file())
            self.assertTrue((run / "cache" / "03_current_owners_enriched.csv").is_file())
            joined = read_csv(run / "cache" / "01_joined_parcels.csv")
            zones = {row["parcel_id"]: row["verified_zoning_subdistrict"] for row in joined}
            self.assertEqual(zones["A1"], "R2")
            self.assertEqual(zones["OUT"], "")
            tier_a = read_csv(run / "tier_a.csv")
            self.assertEqual(tier_a[0]["owner_name"], "JANE DOE")
            self.assertEqual(tier_a[0]["last_sale_price_display"], "250,000")
            dedupe = json.loads((run / "new_unique" / "dedupe_manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(dedupe["new_counts"]["tier_a_new"], 1)
            self.assertEqual(dedupe["new_counts"]["excluded_new"], 1)
            self.assertEqual(dedupe["new_counts"]["all_new"], 3)


class MockFixtureTests(unittest.TestCase):
    def test_mock_fixture_scores_offline(self):
        """The shipped 100-parcel fixture runs through tiering without ArcGIS."""
        payload = json.loads(helpers.MOCK_PARCELS.read_text(encoding="utf-8"))
        features = payload["features"]
        self.assertEqual(payload["type"], "FeatureCollection")
        self.assertEqual(len(features), 100)
        self.assertEqual(len({f["properties"]["MAP_PAR_ID"] for f in features}), 100)

        r2_uses = {
            "RESIDENTIAL LAND",
            "RES LAND (Secondary)",
            "SINGLE FAM DWELLING",
            "TWO-FAM DWELLING",
        }
        zones = {}
        for feat in features:
            props = feat["properties"]
            pid = str(props["MAP_PAR_ID"])
            self.assertIn(props["CITY"], helpers.load_config().cities)
            self.assertIn("FULL_ADDRESS", props)
            self.assertIn("OWNER", props)
            lu = props.get("LU_DESC") or ""
            if lu == "THREE-FAM DWELLING":
                zones[pid] = ("3F-6000", "Dorchester Neighborhood")
            elif lu in r2_uses:
                zones[pid] = ("R2", "Dorchester Neighborhood")
            else:
                zones[pid] = ("R1", "Dorchester Neighborhood")

        with TemporaryDirectory() as tmp:
            outputs = Path(tmp)
            cfg = helpers.load_config()
            cfg.outputs_dir = outputs
            pipe = ScoringPipeline(cfg)
            pipe.owners.fetch = lambda parcel_ids: {}
            run = outputs / "mock"
            cache = run / "cache"
            cache.mkdir(parents=True)
            manifest = pipe.run_tiering(
                run_dir=run,
                cache_dir=cache,
                parcels=features,
                zone_by_pid=zones,
                sales_map={},
                reuse_note="mock-fixture",
                do_dedupe=True,
            )
            counts = manifest["counts"]
            self.assertEqual(counts["input_parcels"], 100)
            self.assertEqual(counts["qualified"], 100)
            self.assertEqual(
                counts["tier_a"] + counts["tier_b"] + counts["tier_c"] + counts["excluded_institutional"],
                100,
            )
            self.assertGreater(counts["tier_a"] + counts["tier_b"] + counts["tier_c"], 0)
            for name in (
                "tier_a.csv",
                "tier_b.csv",
                "tier_c.csv",
                "excluded.csv",
                "output_tier_a.csv",
                "output_tier_b.csv",
                "output_tier_c.csv",
            ):
                self.assertTrue((run / name).is_file(), name)
            scored_ids = []
            for name in ("tier_a.csv", "tier_b.csv", "tier_c.csv", "excluded.csv"):
                scored_ids.extend(row["parcel_id"] for row in read_csv(run / name))
            self.assertEqual(sorted(scored_ids), sorted(zones))
            # Every client file uses the delivery header, even when a tier is empty.
            for name in ("output_tier_a.csv", "output_tier_b.csv", "output_tier_c.csv"):
                header = (run / name).read_text(encoding="utf-8").splitlines()[0]
                self.assertEqual(header.split(","), DELIVERY_COLUMNS)
            dedupe = json.loads((run / "new_unique" / "dedupe_manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(dedupe["new_counts"]["all_new"], 100)


if __name__ == "__main__":
    unittest.main()
