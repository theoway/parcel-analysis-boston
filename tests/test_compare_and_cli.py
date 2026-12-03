"""compare_runs and run_scoring argument handling. No live scoring."""

from __future__ import annotations

import csv
import json
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import helpers
from compare_runs import index_rows, load_manifest, main as compare_main
from scoring_pipeline import write_csv
import run_scoring


def write_run(directory: Path, rows_by_file, counts):
    directory.mkdir(parents=True, exist_ok=True)
    cache = directory / "cache"
    cache.mkdir(exist_ok=True)
    (cache / "run_manifest.json").write_text(
        json.dumps({"counts": counts}),
        encoding="utf-8",
    )
    for name, rows in rows_by_file.items():
        write_csv(directory / name, rows)


class CompareRunTests(unittest.TestCase):
    def test_load_manifest_missing_is_empty(self):
        with TemporaryDirectory() as tmp:
            self.assertEqual(load_manifest(Path(tmp)), {})

    def test_index_rows_skips_blank_ids_and_missing_files(self):
        with TemporaryDirectory() as tmp:
            run = Path(tmp)
            write_csv(
                run / "tier_a.csv",
                [
                    {"parcel_id": "1", "tier": "A", "tier_reasons": "PROMOTE_A"},
                    {"parcel_id": "", "tier": "A"},
                ],
            )
            write_csv(
                run / "excluded.csv",
                [{"parcel_id": "9", "tier": "", "tier_reasons": "EXCL"}],
            )
            indexed = index_rows(run)
            self.assertEqual(set(indexed), {"1", "9"})
            self.assertEqual(indexed["1"]["_file"], "tier_a.csv")
            self.assertEqual(indexed["9"]["_file"], "excluded.csv")

    def test_later_file_replaces_an_earlier_parcel(self):
        # index_rows walks tier_a, tier_b, tier_c, then excluded, and the
        # last file that contains an id wins.
        with TemporaryDirectory() as tmp:
            run = Path(tmp)
            write_csv(run / "tier_a.csv", [{"parcel_id": "1", "tier": "A"}])
            write_csv(run / "tier_c.csv", [{"parcel_id": "1", "tier": "C"}])
            self.assertEqual(index_rows(run)["1"]["tier"], "C")
            self.assertEqual(index_rows(run)["1"]["_file"], "tier_c.csv")

    def test_compare_writes_the_spotlight_report(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            old = root / "old"
            new = root / "new"
            write_run(
                old,
                {
                    "tier_a.csv": [
                        {
                            "parcel_id": "100",
                            "tier": "A",
                            "owner_mailing_different": "N",
                            "tier_reasons": "START:B | PROMOTE_A",
                        }
                    ]
                },
                {"tier_a": 1, "tier_b": 0, "tier_c": 0},
            )
            write_run(
                new,
                {
                    "tier_b.csv": [
                        {
                            "parcel_id": "100",
                            "tier": "B",
                            "owner_mailing_different": "Y",
                            "tier_reasons": "A_GATE:A->B",
                        }
                    ]
                },
                {"tier_a": 0, "tier_b": 1, "tier_c": 0},
            )
            out = root / "report.json"
            argv = [
                "compare_runs.py",
                "--old",
                str(old),
                "--new",
                str(new),
                "--parcels",
                "100, missing",
                "--out",
                str(out),
            ]
            with patch.object(sys, "argv", argv):
                compare_main()
            report = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(report["old_counts"]["tier_a"], 1)
            self.assertEqual(report["new_counts"]["tier_b"], 1)
            self.assertEqual(report["old_run"], str(old))
            self.assertEqual(report["new_run"], str(new))
            by_id = {item["parcel_id"]: item for item in report["spotlight_parcels"]}
            self.assertEqual(by_id["100"]["old"]["tier"], "A")
            self.assertEqual(by_id["100"]["old"]["file"], "tier_a.csv")
            self.assertEqual(by_id["100"]["new"]["tier"], "B")
            self.assertEqual(by_id["100"]["new"]["owner_mailing_different"], "Y")
            self.assertIn("A_GATE", by_id["100"]["new"]["tier_reasons"])
            self.assertIsNone(by_id["missing"]["old"])
            self.assertIsNone(by_id["missing"]["new"])

    def test_default_output_path_is_under_the_new_run_cache(self):
        with TemporaryDirectory() as tmp:
            old = Path(tmp) / "old"
            new = Path(tmp) / "new"
            write_run(old, {}, {"tier_a": 0})
            write_run(new, {}, {"tier_a": 0})
            argv = ["compare_runs.py", "--old", str(old), "--new", str(new), "--parcels", ""]
            with patch.object(sys, "argv", argv):
                compare_main()
            report_path = new / "cache" / "absentee_compare.json"
            self.assertTrue(report_path.is_file())
            report = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertEqual(report["spotlight_parcels"], [])

    def test_missing_manifest_counts_are_null(self):
        with TemporaryDirectory() as tmp:
            old = Path(tmp) / "old"
            new = Path(tmp) / "new"
            old.mkdir()
            new.mkdir()
            out = Path(tmp) / "out.json"
            argv = [
                "compare_runs.py",
                "--old",
                str(old),
                "--new",
                str(new),
                "--parcels",
                "1",
                "--out",
                str(out),
            ]
            with patch.object(sys, "argv", argv):
                compare_main()
            report = json.loads(out.read_text(encoding="utf-8"))
            self.assertIsNone(report["old_counts"])
            self.assertIsNone(report["new_counts"])
            self.assertIsNone(report["spotlight_parcels"][0]["old"])


class CliTests(unittest.TestCase):
    def test_help_exits_cleanly(self):
        with patch.object(sys, "argv", ["run_scoring.py", "--help"]):
            with self.assertRaises(SystemExit) as caught:
                run_scoring.main()
        self.assertEqual(caught.exception.code, 0)

    def test_unknown_flag_exits_with_an_error(self):
        with patch.object(sys, "argv", ["run_scoring.py", "--not-a-flag"]):
            with self.assertRaises(SystemExit) as caught:
                run_scoring.main()
        self.assertEqual(caught.exception.code, 2)

    def test_flags_are_forwarded_to_the_pipeline(self):
        captured = {}

        class FakePipeline:
            def __init__(self, cfg):
                captured["cfg"] = cfg

            def run(self, **kwargs):
                captured["run"] = kwargs

        settings = helpers.SETTINGS_PATH
        with TemporaryDirectory() as tmp:
            absolute = Path(tmp) / "baseline"
            argv = [
                "run_scoring.py",
                "--settings",
                str(settings),
                "--dedupe",
                "--refresh-owners",
                "--reuse-join-cache",
                "2026-01-01_000000",
                "--dedupe-against",
                f"one, two, ,{absolute}",
            ]
            with patch.object(run_scoring, "ScoringPipeline", FakePipeline), patch.object(
                sys, "argv", argv
            ):
                run_scoring.main()
        self.assertEqual(captured["cfg"].settings_path, settings)
        run = captured["run"]
        self.assertTrue(run["dedupe"])
        self.assertTrue(run["refresh_owners"])
        self.assertEqual(run["reuse_join_cache"], "2026-01-01_000000")
        self.assertEqual(
            run["dedupe_against"],
            [
                helpers.ROOT / "outputs" / "one",
                helpers.ROOT / "outputs" / "two",
                absolute,
            ],
        )

    def test_default_invocation_does_not_dedupe_or_refresh(self):
        captured = {}

        class FakePipeline:
            def __init__(self, cfg):
                captured["settings"] = cfg.settings_path

            def run(self, **kwargs):
                captured["run"] = kwargs

        with patch.object(run_scoring, "ScoringPipeline", FakePipeline), patch.object(
            sys, "argv", ["run_scoring.py"]
        ):
            run_scoring.main()
        self.assertEqual(captured["settings"], helpers.SETTINGS_PATH)
        self.assertEqual(captured["run"]["dedupe"], False)
        self.assertEqual(captured["run"]["refresh_owners"], False)
        self.assertEqual(captured["run"]["reuse_join_cache"], "")
        self.assertIsNone(captured["run"]["dedupe_against"])

    def test_format_output_tiers_rebuilds_delivery_files(self):
        with TemporaryDirectory() as tmp:
            run = Path(tmp) / "run1"
            run.mkdir()
            with (run / "tier_a.csv").open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(
                    handle,
                    fieldnames=["parcel_id", "property_address", "hold_duration_years"],
                )
                writer.writeheader()
                writer.writerow(
                    {
                        "parcel_id": "42",
                        "property_address": "1 MAIN ST",
                        "hold_duration_years": "11.2",
                    }
                )
            settings = Path(tmp) / "settings.yml"
            settings.write_text(
                f"paths:\n  outputs_dir: \"{tmp}\"\n  data_dir: data\n  config_dir: config\n",
                encoding="utf-8",
            )
            argv = [
                "run_scoring.py",
                "--settings",
                str(settings),
                "--format-output-tiers",
                "run1",
            ]
            with patch.object(sys, "argv", argv):
                run_scoring.main()
            with (run / "output_tier_a.csv").open(encoding="utf-8", newline="") as handle:
                delivered = list(csv.DictReader(handle))
            self.assertEqual(delivered[0]["Parcel ID"], "42")
            self.assertEqual(delivered[0]["Property Address"], "1 MAIN ST")
            self.assertEqual(delivered[0]["Hold duration"], "11")
            with (run / "output_tier_b.csv").open(encoding="utf-8", newline="") as handle:
                self.assertEqual(list(csv.DictReader(handle)), [])
            self.assertTrue((run / "output_tier_c.csv").is_file())

    def test_format_output_tiers_accepts_an_absolute_directory(self):
        with TemporaryDirectory() as tmp:
            run = Path(tmp) / "absolute-run"
            run.mkdir()
            write_csv(run / "tier_c.csv", [{"parcel_id": "7", "neighborhood": "ROXBURY"}])
            argv = ["run_scoring.py", "--format-output-tiers", str(run)]
            with patch.object(sys, "argv", argv):
                run_scoring.main()
            with (run / "output_tier_c.csv").open(encoding="utf-8", newline="") as handle:
                rows = list(csv.DictReader(handle))
            self.assertEqual(rows[0]["Parcel ID"], "7")
            self.assertEqual(rows[0]["Neighborhood"], "ROXBURY")


if __name__ == "__main__":
    unittest.main()
