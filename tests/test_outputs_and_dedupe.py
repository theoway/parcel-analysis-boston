"""CSV writers, delivery columns, sales reuse, and new-parcel dedupe."""

from __future__ import annotations

import csv
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import helpers
from scoring_pipeline import (
    DELIVERY_COLUMNS,
    OUTPUT_COLUMNS,
    PARCEL_PORTAL_URL,
    ScoringPipeline,
    format_output_tiers_from_run,
    row_to_delivery,
    write_csv,
    write_output_tier_csvs,
)


def read_csv(path: Path):
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


class DeliveryTests(unittest.TestCase):
    def test_row_to_delivery_maps_every_client_column(self):
        row = {column: "" for column in OUTPUT_COLUMNS}
        row.update(
            {
                "parcel_id": "0702749000",
                "property_address": "110 BAYBY ST",
                "neighborhood": "DORCHESTER",
                "verified_zoning_subdistrict": "3F-6000",
                "current_use": "Three-family",
                "lot_size_sf": 3300,
                "building_sqft": 4192,
                "year_built": 1905,
                "last_sale_date": "2001-04-01",
                "last_sale_price_display": "non-market transfer",
                "owner_name": "ESTATE OF ASHWICK",
                "owner_mailing_address": "58 ELMNER ST, BOSTON, MA 02115",
                "owner_mailing_different": "Y",
                "lot_to_building_ratio": 0.7872,
                "multi_property_flag": "N",
                "hold_duration_years": 25.0,
            }
        )
        delivered = row_to_delivery(row)
        self.assertEqual(list(delivered.keys()), DELIVERY_COLUMNS)
        self.assertEqual(delivered["Parcel ID"], "0702749000")
        self.assertEqual(delivered["Neighborhood"], "DORCHESTER")
        self.assertEqual(delivered["Hold duration"], "25")
        self.assertEqual(
            delivered["Verified"],
            PARCEL_PORTAL_URL.format(parcel_id="0702749000"),
        )
        self.assertEqual(delivered["Last Sale Price"], "non-market transfer")
        self.assertEqual(delivered["Owner-Mailing-Different (Y/N)"], "Y")

    def test_hold_duration_edges(self):
        self.assertEqual(row_to_delivery({"hold_duration_years": ""})["Hold duration"], "")
        self.assertEqual(row_to_delivery({"hold_duration_years": None})["Hold duration"], "")
        self.assertEqual(row_to_delivery({"hold_duration_years": 19.9})["Hold duration"], "19")
        self.assertEqual(row_to_delivery({"hold_duration_years": "8"})["Hold duration"], "8")
        self.assertEqual(
            row_to_delivery({"hold_duration_years": "n/a"})["Hold duration"],
            "n/a",
        )

    def test_blank_parcel_has_no_portal_link(self):
        delivered = row_to_delivery({"parcel_id": "  "})
        self.assertEqual(delivered["Parcel ID"], "")
        self.assertEqual(delivered["Verified"], "")

    def test_write_output_tiers_and_rebuild(self):
        with TemporaryDirectory() as tmp:
            run = Path(tmp)
            internal = {
                "parcel_id": "1",
                "property_address": "1 OAK ST",
                "neighborhood": "ROXBURY",
                "verified_zoning_subdistrict": "R1",
                "current_use": "Single-family",
                "lot_size_sf": 9000,
                "building_sqft": 2000,
                "year_built": 1910,
                "last_sale_date": "2010-01-01",
                "last_sale_price_display": "250,000",
                "owner_name": "JANE DOE",
                "owner_mailing_address": "9 PINE AVE",
                "owner_mailing_different": "Y",
                "lot_to_building_ratio": 4.5,
                "multi_property_flag": "N",
                "hold_duration_years": 16,
            }
            write_csv(run / "tier_a.csv", [internal])
            write_csv(run / "tier_b.csv", [])
            # tier_c is intentionally missing so the rebuild records a zero.
            counts = format_output_tiers_from_run(run)
            self.assertEqual(counts, {"A": 1, "B": 0, "C": 0})
            delivered = read_csv(run / "output_tier_a.csv")
            self.assertEqual(len(delivered), 1)
            self.assertEqual(delivered[0]["Parcel ID"], "1")
            self.assertEqual(delivered[0]["Hold duration"], "16")
            self.assertEqual(read_csv(run / "output_tier_b.csv"), [])
            self.assertEqual(read_csv(run / "output_tier_c.csv"), [])
            header = (run / "output_tier_a.csv").read_text(encoding="utf-8").splitlines()[0]
            self.assertEqual(header.split(","), DELIVERY_COLUMNS)

    def test_write_csv_appends_extra_columns(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "excluded.csv"
            write_csv(
                path,
                [{"parcel_id": "9", "exclusion_reason": "institutional_owner"}],
                extra_cols=["exclusion_reason"],
            )
            rows = read_csv(path)
            self.assertEqual(rows[0]["parcel_id"], "9")
            self.assertEqual(rows[0]["exclusion_reason"], "institutional_owner")
            self.assertIn("exclusion_reason", path.read_text(encoding="utf-8").splitlines()[0])

    def test_write_output_tier_csvs_tolerates_a_missing_key(self):
        with TemporaryDirectory() as tmp:
            run = Path(tmp)
            write_output_tier_csvs(run, {"A": [{"parcel_id": "5", "hold_duration_years": 3}]})
            self.assertEqual(read_csv(run / "output_tier_a.csv")[0]["Parcel ID"], "5")
            self.assertEqual(read_csv(run / "output_tier_b.csv"), [])
            self.assertEqual(read_csv(run / "output_tier_c.csv"), [])


class SalesReuseTests(unittest.TestCase):
    def test_prices_are_parsed_from_prior_scored_rows(self):
        with TemporaryDirectory() as tmp:
            run = Path(tmp)
            cache = run / "cache"
            cache.mkdir()
            write_csv(
                cache / "04_tier_scored.csv",
                [
                    {
                        "parcel_id": "1",
                        "last_sale_date": "2015-04-01",
                        "last_sale_price_display": "250,000",
                    },
                    {
                        "parcel_id": "2",
                        "last_sale_date": "2020-01-01",
                        "last_sale_price_display": "non-market transfer",
                    },
                    {
                        "parcel_id": "3",
                        "last_sale_date": "2018-06-01",
                        "last_sale_price_display": "combined: $12,500 (2 parcels)",
                    },
                    {
                        "parcel_id": "4",
                        "last_sale_date": "",
                        "last_sale_price_display": "not-a-number",
                    },
                    {
                        "parcel_id": "",
                        "last_sale_date": "2010-01-01",
                        "last_sale_price_display": "10",
                    },
                ],
            )
            write_csv(
                run / "excluded.csv",
                [
                    {
                        "parcel_id": "1",
                        "last_sale_date": "1999-01-01",
                        "last_sale_price_display": "1",
                    },
                    {
                        "parcel_id": "5",
                        "last_sale_date": "2001-01-01",
                        "last_sale_price_display": "80,000",
                    },
                ],
            )
            sales = ScoringPipeline.load_sales_map_from_prior_scored(run)
            self.assertEqual(sales["1"]["latest_sales_price"], 250000.0)
            self.assertEqual(sales["1"]["latest_sales_date"], "2015-04-01")
            self.assertEqual(sales["2"]["latest_sales_price"], 0.0)
            self.assertEqual(sales["3"]["latest_sales_price"], 12500.0)
            self.assertIsNone(sales["4"]["latest_sales_price"])
            self.assertIsNone(sales["4"]["latest_sales_date"])
            self.assertEqual(sales["5"]["latest_sales_price"], 80000.0)
            self.assertNotIn("", sales)

    def test_missing_prior_files_yield_an_empty_map(self):
        with TemporaryDirectory() as tmp:
            self.assertEqual(
                ScoringPipeline.load_sales_map_from_prior_scored(Path(tmp)),
                {},
            )

    def test_zone_map_skips_blank_zone_or_id(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "01_joined_parcels.csv"
            write_csv(
                path,
                [
                    {"parcel_id": "1", "verified_zoning_subdistrict": "R2"},
                    {"parcel_id": "2", "verified_zoning_subdistrict": ""},
                    {"parcel_id": "", "verified_zoning_subdistrict": "R1"},
                ],
            )
            zones = ScoringPipeline.load_zone_map_from_join_cache(path)
            self.assertEqual(zones, {"1": "R2"})


class DedupeTests(unittest.TestCase):
    def _pipe(self, outputs: Path) -> ScoringPipeline:
        cfg = helpers.load_config()
        cfg.outputs_dir = outputs
        return ScoringPipeline(cfg)

    def test_history_file_and_prior_run_are_both_baselines(self):
        with TemporaryDirectory() as tmp:
            outputs = Path(tmp)
            history = outputs / "_history"
            history.mkdir()
            (history / "seen_parcel_ids.txt").write_text("111\n\n222\n", encoding="utf-8")
            prior = outputs / "2020-01-01_000000"
            prior.mkdir()
            write_csv(prior / "tier_a.csv", [{"parcel_id": "333"}])
            write_csv(prior / "excluded.csv", [{"parcel_id": "444", "exclusion_reason": "x"}])
            pipe = self._pipe(outputs)
            seen, used = pipe.load_seen_parcel_ids([history, prior, outputs / "missing"])
            self.assertEqual(seen, {"111", "222", "333", "444"})
            self.assertEqual(len(used), 2)

    def test_a_run_folder_with_a_history_file_ignores_its_csvs(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            (base / "seen_parcel_ids.txt").write_text("10\n", encoding="utf-8")
            write_csv(base / "tier_a.csv", [{"parcel_id": "99"}])
            pipe = self._pipe(base)
            seen, _used = pipe.load_seen_parcel_ids([base])
            self.assertEqual(seen, {"10"})

    def test_history_directory_without_the_text_file_still_reads_csvs(self):
        # The seen-id file short-circuits CSV loading only when it exists.
        # A _history folder that has tier files and no text file still contributes.
        with TemporaryDirectory() as tmp:
            history = Path(tmp) / "_history"
            history.mkdir()
            write_csv(history / "tier_a.csv", [{"parcel_id": "99"}])
            pipe = self._pipe(Path(tmp))
            seen, used = pipe.load_seen_parcel_ids([history])
            self.assertEqual(seen, {"99"})
            self.assertEqual(used, [str(history)])

    def test_write_dedupe_outputs_keeps_only_unseen_ids(self):
        with TemporaryDirectory() as tmp:
            outputs = Path(tmp)
            prior = outputs / "old"
            prior.mkdir()
            # A folder counts as a previous run when tier_a.csv or excluded.csv exists.
            write_csv(prior / "tier_a.csv", [])
            write_csv(prior / "tier_b.csv", [{"parcel_id": "KEEP-OUT"}])
            run = outputs / "new"
            run.mkdir()
            pipe = self._pipe(outputs)
            tiers = {
                "A": [
                    {"parcel_id": "NEW-A", "tier": "A", "neighborhood": "DORCHESTER"},
                    {"parcel_id": "KEEP-OUT", "tier": "A"},
                ],
                "B": [{"parcel_id": "", "tier": "B"}],
                "C": [{"parcel_id": "NEW-C", "tier": "C"}],
            }
            excluded = [
                {
                    "parcel_id": "NEW-X",
                    "tier": "",
                    "exclusion_reason": "institutional_owner",
                }
            ]
            info = pipe.write_dedupe_outputs(
                run_dir=run,
                tier_rows=tiers,
                excluded_out=excluded,
                against=None,
            )
            self.assertEqual(info["baseline_parcel_ids"], 1)
            self.assertEqual(info["new_counts"]["tier_a_new"], 1)
            self.assertEqual(info["new_counts"]["tier_b_new"], 0)
            self.assertEqual(info["new_counts"]["tier_c_new"], 1)
            self.assertEqual(info["new_counts"]["excluded_new"], 1)
            self.assertEqual(info["new_counts"]["all_new"], 3)
            new_a = read_csv(run / "new_unique" / "tier_a_new.csv")
            self.assertEqual([row["parcel_id"] for row in new_a], ["NEW-A"])
            excluded_new = read_csv(run / "new_unique" / "excluded_new.csv")
            self.assertEqual(excluded_new[0]["tier"], "EXCL")
            self.assertEqual(excluded_new[0]["exclusion_reason"], "institutional_owner")
            manifest = json.loads(
                (run / "new_unique" / "dedupe_manifest.json").read_text(encoding="utf-8")
            )
            self.assertEqual(manifest["new_counts"]["all_new"], 3)
            all_new = read_csv(run / "new_unique" / "all_new.csv")
            self.assertEqual(
                [row["parcel_id"] for row in all_new],
                ["NEW-A", "NEW-C", "NEW-X"],
            )

    def test_explicit_baselines_replace_the_outputs_scan(self):
        with TemporaryDirectory() as tmp:
            outputs = Path(tmp) / "outputs"
            outputs.mkdir()
            decoy = outputs / "decoy"
            decoy.mkdir()
            write_csv(decoy / "tier_a.csv", [{"parcel_id": "DECOY"}])
            baseline = Path(tmp) / "baseline"
            baseline.mkdir()
            write_csv(baseline / "tier_a.csv", [{"parcel_id": "BASE"}])
            run = outputs / "run"
            run.mkdir()
            pipe = self._pipe(outputs)
            info = pipe.write_dedupe_outputs(
                run_dir=run,
                tier_rows={
                    "A": [{"parcel_id": "DECOY"}, {"parcel_id": "BASE"}, {"parcel_id": "FRESH"}],
                    "B": [],
                    "C": [],
                },
                excluded_out=[],
                against=[baseline],
            )
            self.assertEqual(info["baseline_parcel_ids"], 1)
            ids = [row["parcel_id"] for row in read_csv(run / "new_unique" / "tier_a_new.csv")]
            self.assertEqual(ids, ["DECOY", "FRESH"])


if __name__ == "__main__":
    unittest.main()
