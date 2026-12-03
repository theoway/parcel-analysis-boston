"""current_owners cache, fetch parsing, and the name fallback."""

from __future__ import annotations

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import helpers
from owners import CURRENT_OWNERS_QUERY_URL, OWNERS_CACHE_NAME, OwnerEnricher
from scoring_pipeline import OUTPUT_COLUMNS


class Response:
    def __init__(self, payload):
        self.payload = payload

    def read(self):
        return json.dumps(self.payload).encode()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class CacheTests(unittest.TestCase):
    def test_missing_cache_is_empty(self):
        missing = Path("/tmp/does-not-exist-owners.csv")
        self.assertEqual(OwnerEnricher.load_cache(missing), {})

    def test_round_trip_keeps_non_empty_names(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "cache" / OWNERS_CACHE_NAME
            OwnerEnricher.write_cache(
                path,
                {"20": "DOE JANE", "10": "SMITH JOHN"},
                OUTPUT_COLUMNS,
            )
            loaded = OwnerEnricher.load_cache(path)
            self.assertEqual(loaded, {"10": "SMITH JOHN", "20": "DOE JANE"})
            text = path.read_text(encoding="utf-8")
            self.assertIn("parcel_id", text)
            self.assertIn("owner_name", text)

    def test_blank_rows_are_skipped(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "owners.csv"
            path.write_text(
                "parcel_id,owner_name\n100,JANE\n,NO ID\n200,\n300,  DOE  \n",
                encoding="utf-8",
            )
            self.assertEqual(
                OwnerEnricher.load_cache(path),
                {"100": "JANE", "300": "DOE"},
            )

    def test_write_cache_creates_parent_directories(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "a" / "b" / "owners.csv"
            OwnerEnricher.write_cache(path, {}, OUTPUT_COLUMNS)
            self.assertTrue(path.is_file())
            self.assertEqual(OwnerEnricher.load_cache(path), {})


class FetchTests(unittest.TestCase):
    def test_empty_id_list_does_not_call_the_service(self):
        enricher = OwnerEnricher()
        with patch("owners.urllib.request.urlopen") as urlopen:
            self.assertEqual(enricher.fetch([]), {})
            urlopen.assert_not_called()

    def test_latest_fiscal_period_is_joined_in_seqno_order(self):
        payload = {
            "features": [
                self._row("100", 2024, 1, 2, "SECOND"),
                self._row("100", 2024, 1, 1, "FIRST"),
                self._row("100", 2023, 4, 1, "OLD YEAR"),
                self._row("100", 2024, 1, 3, "SECOND"),
                self._row("200", 2025, 2, 1, "ONLY"),
                self._row("300", 2020, 1, 1, ""),
                self._row("", 2025, 1, 1, "NO PARCEL"),
            ]
        }
        enricher = OwnerEnricher(chunk_size=2)
        with patch("owners.urllib.request.urlopen", return_value=Response(payload)):
            owners = enricher.fetch(["100", "200", "300"])
        # Consecutive duplicate "SECOND" is dropped. Older fiscal year is dropped.
        self.assertEqual(owners["100"], "FIRST SECOND")
        self.assertEqual(owners["200"], "ONLY")
        self.assertNotIn("300", owners)

    def test_later_quarter_replaces_an_earlier_quarter(self):
        payload = {
            "features": [
                self._row("100", 2024, 1, 1, "Q1"),
                self._row("100", 2024, 3, 1, "Q3 LINE"),
                self._row("100", 2024, 3, 2, "Q3 NEXT"),
            ]
        }
        enricher = OwnerEnricher()
        with patch("owners.urllib.request.urlopen", return_value=Response(payload)):
            owners = enricher.fetch(["100"])
        self.assertEqual(owners["100"], "Q3 LINE Q3 NEXT")

    def test_a_failed_chunk_is_skipped(self):
        enricher = OwnerEnricher(chunk_size=1)

        def open_url(url, timeout=90):
            if "100" in url:
                raise TimeoutError("down")
            return Response({"features": [self._row("200", 2026, 1, 1, "OK")]})

        with patch("owners.urllib.request.urlopen", side_effect=open_url):
            owners = enricher.fetch(["100", "200"])
        self.assertEqual(owners, {"200": "OK"})

    def test_query_uses_the_configured_url_and_fields(self):
        seen = []

        def open_url(url, timeout=90):
            seen.append(url)
            return Response({"features": []})

        enricher = OwnerEnricher(query_url="https://example.test/query", chunk_size=50)
        with patch("owners.urllib.request.urlopen", side_effect=open_url):
            self.assertEqual(enricher.fetch(["10", "20"]), {})
        self.assertEqual(len(seen), 1)
        self.assertTrue(seen[0].startswith("https://example.test/query?"))
        self.assertIn("parcel_id", seen[0])
        self.assertIn("owner_name", seen[0])
        self.assertIn("fiscal_year", seen[0])
        self.assertIn("10", seen[0])
        self.assertIn("20", seen[0])

    def test_default_service_url(self):
        self.assertIn("FeatureServer/7/query", CURRENT_OWNERS_QUERY_URL)
        self.assertIn("properties_boston_gov", CURRENT_OWNERS_QUERY_URL)

    def test_missing_attributes_are_ignored(self):
        payload = {"features": [{"attributes": None}, {}]}
        enricher = OwnerEnricher()
        with patch("owners.urllib.request.urlopen", return_value=Response(payload)):
            self.assertEqual(enricher.fetch(["100"]), {})

    def test_null_fiscal_fields_sort_as_zero(self):
        payload = {
            "features": [
                {
                    "attributes": {
                        "parcel_id": "100",
                        "fiscal_year": None,
                        "quarter": None,
                        "seqno": None,
                        "owner_name": "UNKNOWN PERIOD",
                    }
                }
            ]
        }
        enricher = OwnerEnricher()
        with patch("owners.urllib.request.urlopen", return_value=Response(payload)):
            owners = enricher.fetch(["100"])
        self.assertEqual(owners["100"], "UNKNOWN PERIOD")

    @staticmethod
    def _row(pid, year, quarter, seq, name):
        return {
            "attributes": {
                "parcel_id": pid,
                "fiscal_year": year,
                "quarter": quarter,
                "seqno": seq,
                "owner_name": name,
            }
        }


class ResolveTests(unittest.TestCase):
    def test_prior_cache_skips_the_network_when_every_id_is_present(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            prior = root / "prior" / "cache" / OWNERS_CACHE_NAME
            current = root / "run" / "cache" / OWNERS_CACHE_NAME
            OwnerEnricher.write_cache(prior, {"100": "CACHED NAME"}, OUTPUT_COLUMNS)
            enricher = OwnerEnricher()
            with patch.object(enricher, "fetch", side_effect=AssertionError("network")):
                owners = enricher.resolve(
                    ["100"],
                    cache_path=current,
                    prior_cache=prior,
                    output_columns=OUTPUT_COLUMNS,
                )
            self.assertEqual(owners["100"], "CACHED NAME")
            self.assertEqual(OwnerEnricher.load_cache(current)["100"], "CACHED NAME")

    def test_current_cache_is_used_when_there_is_no_prior(self):
        with TemporaryDirectory() as tmp:
            current = Path(tmp) / OWNERS_CACHE_NAME
            OwnerEnricher.write_cache(current, {"100": "ALREADY"}, OUTPUT_COLUMNS)
            enricher = OwnerEnricher()
            with patch.object(enricher, "fetch", side_effect=AssertionError("network")):
                owners = enricher.resolve(["100"], cache_path=current)
            self.assertEqual(owners, {"100": "ALREADY"})

    def test_only_missing_ids_are_fetched(self):
        with TemporaryDirectory() as tmp:
            prior = Path(tmp) / "prior.csv"
            current = Path(tmp) / "current.csv"
            OwnerEnricher.write_cache(prior, {"100": "CACHED"}, OUTPUT_COLUMNS)
            enricher = OwnerEnricher()
            with patch.object(enricher, "fetch", return_value={"200": "FRESH"}) as fetch:
                owners = enricher.resolve(
                    ["100", "200"],
                    cache_path=current,
                    prior_cache=prior,
                    output_columns=OUTPUT_COLUMNS,
                )
            fetch.assert_called_once_with(["200"])
            self.assertEqual(owners["100"], "CACHED")
            self.assertEqual(owners["200"], "FRESH")

    def test_refresh_ignores_the_cache(self):
        with TemporaryDirectory() as tmp:
            prior = Path(tmp) / "prior.csv"
            current = Path(tmp) / "current.csv"
            OwnerEnricher.write_cache(prior, {"100": "OLD"}, OUTPUT_COLUMNS)
            enricher = OwnerEnricher()
            with patch.object(enricher, "fetch", return_value={"100": "NEW"}) as fetch:
                owners = enricher.resolve(
                    ["100"],
                    cache_path=current,
                    prior_cache=prior,
                    refresh=True,
                    output_columns=OUTPUT_COLUMNS,
                )
            fetch.assert_called_once_with(["100"])
            self.assertEqual(owners["100"], "NEW")

    def test_no_output_columns_skips_the_cache_write(self):
        with TemporaryDirectory() as tmp:
            current = Path(tmp) / "owners.csv"
            enricher = OwnerEnricher()
            with patch.object(enricher, "fetch", return_value={"100": "JANE"}):
                owners = enricher.resolve(["100"], cache_path=current)
            self.assertEqual(owners, {"100": "JANE"})
            self.assertFalse(current.exists())

    def test_resolve_name_prefers_the_enriched_value(self):
        props = {"OWNER": "TRUNCATED", "OWNER1": "OTHER"}
        self.assertEqual(
            OwnerEnricher.resolve_name(props, {"100": "FULL NAME"}, "100"),
            "FULL NAME",
        )
        self.assertEqual(
            OwnerEnricher.resolve_name(props, {}, "100"),
            "TRUNCATED",
        )
        self.assertEqual(
            OwnerEnricher.resolve_name({"OWNER1": "SECOND LINE"}, {}, "100"),
            "SECOND LINE",
        )
        self.assertEqual(OwnerEnricher.resolve_name({}, {"100": "  "}, "100"), "")

    def test_pipeline_uses_an_enricher(self):
        pipe = helpers.load_pipeline()
        self.assertIsInstance(pipe.owners, OwnerEnricher)
        self.assertEqual(pipe.owners.chunk_size, 50)


if __name__ == "__main__":
    unittest.main()
