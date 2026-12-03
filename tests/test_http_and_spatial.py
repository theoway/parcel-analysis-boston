"""ArcGIS paging, sales fetch, zoning cache, and the parcel/zone spatial join."""

from __future__ import annotations

import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import helpers
from scoring_pipeline import (
    ScoringPipeline,
    fetch_geojson_features,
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


class FetchGeoJsonTests(unittest.TestCase):
    def test_pages_until_a_short_batch(self):
        pages = [
            {"features": [{"id": 1}, {"id": 2}]},
            {"features": [{"id": 3}]},
        ]
        seen = []

        def open_url(url, timeout=180):
            seen.append(url)
            return Response(pages[len(seen) - 1])

        with patch("scoring_pipeline.urllib.request.urlopen", side_effect=open_url):
            features = fetch_geojson_features(
                "https://example.test/query",
                "CITY = 'DORCHESTER'",
                out_fields="MAP_PAR_ID",
                page_size=2,
            )
        self.assertEqual([f["id"] for f in features], [1, 2, 3])
        self.assertEqual(len(seen), 2)
        self.assertIn("resultOffset=0", seen[0])
        self.assertIn("resultOffset=2", seen[1])
        self.assertIn("resultRecordCount=2", seen[0])
        self.assertIn("outFields=MAP_PAR_ID", seen[0])
        self.assertIn("returnGeometry=true", seen[0])
        self.assertIn("DORCHESTER", seen[0])

    def test_empty_first_page_returns_nothing(self):
        with patch(
            "scoring_pipeline.urllib.request.urlopen",
            return_value=Response({"features": []}),
        ):
            self.assertEqual(
                fetch_geojson_features("https://example.test/query", "1=0"),
                [],
            )

    def test_missing_features_key_stops(self):
        with patch(
            "scoring_pipeline.urllib.request.urlopen",
            return_value=Response({}),
        ):
            self.assertEqual(
                fetch_geojson_features("https://example.test/query", "1=1"),
                [],
            )

    def test_geometry_can_be_omitted(self):
        seen = []

        def open_url(url, timeout=180):
            seen.append(url)
            return Response({"features": [{"id": 1}]})

        with patch("scoring_pipeline.urllib.request.urlopen", side_effect=open_url):
            features = fetch_geojson_features(
                "https://example.test/query",
                "1=1",
                return_geometry=False,
                page_size=50,
            )
        self.assertEqual(features, [{"id": 1}])
        self.assertIn("returnGeometry=false", seen[0])

    def test_a_full_page_requests_the_next_offset(self):
        calls = {"n": 0}

        def open_url(url, timeout=180):
            calls["n"] += 1
            if calls["n"] == 1:
                return Response({"features": [{"id": 1}, {"id": 2}]})
            return Response({"features": []})

        with patch("scoring_pipeline.urllib.request.urlopen", side_effect=open_url):
            features = fetch_geojson_features(
                "https://example.test/query",
                "1=1",
                page_size=2,
            )
        self.assertEqual(len(features), 2)
        self.assertEqual(calls["n"], 2)


class FetchSalesTests(unittest.TestCase):
    def test_empty_list(self):
        pipe = helpers.load_pipeline()
        with patch("scoring_pipeline.urllib.request.urlopen") as urlopen:
            self.assertEqual(pipe.fetch_sales([]), {})
            urlopen.assert_not_called()

    def test_attributes_are_stored_by_parcel_id(self):
        payload = {
            "features": [
                {
                    "attributes": {
                        "parcel_id": "100",
                        "latest_sales_date": "2019-05-01",
                        "latest_sales_price": 250000,
                    }
                },
                {"attributes": {}},
                {"attributes": {"parcel_id": "", "latest_sales_price": 1}},
            ]
        }
        pipe = helpers.load_pipeline()
        with patch(
            "scoring_pipeline.urllib.request.urlopen",
            return_value=Response(payload),
        ):
            sales = pipe.fetch_sales(["100"])
        self.assertEqual(sales["100"]["latest_sales_price"], 250000)
        self.assertEqual(len(sales), 1)

    def test_a_failed_chunk_does_not_abort_the_next_chunk(self):
        pipe = helpers.load_pipeline()
        calls = {"n": 0}

        def open_url(url, timeout=90):
            calls["n"] += 1
            if calls["n"] == 1:
                raise OSError("sales down")
            return Response(
                {
                    "features": [
                        {
                            "attributes": {
                                "parcel_id": "LATER",
                                "latest_sales_date": "2020-01-01",
                                "latest_sales_price": 10,
                            }
                        }
                    ]
                }
            )

        ids = [f"P{i:03d}" for i in range(60)]
        with patch("scoring_pipeline.urllib.request.urlopen", side_effect=open_url):
            sales = pipe.fetch_sales(ids)
        self.assertEqual(calls["n"], 2)
        self.assertEqual(sales["LATER"]["latest_sales_price"], 10)


class ZoningCacheTests(unittest.TestCase):
    def _pipe(self, outputs: Path) -> ScoringPipeline:
        cfg = helpers.load_config()
        cfg.outputs_dir = outputs
        return ScoringPipeline(cfg)

    def test_existing_zoning_file_is_reused(self):
        with TemporaryDirectory() as tmp:
            cache = Path(tmp)
            out = cache / "zoning_qualifying_subdistricts.json"
            out.write_text('{"type":"FeatureCollection","features":[1]}', encoding="utf-8")
            pipe = self._pipe(cache / "outputs")
            with patch("scoring_pipeline.fetch_geojson_features") as fetch:
                path = pipe.download_expanded_zoning(cache)
            fetch.assert_not_called()
            self.assertEqual(path, out)

    def test_prior_run_zoning_is_copied(self):
        with TemporaryDirectory() as tmp:
            outputs = Path(tmp)
            prior = outputs / "2020-01-01_000000" / "cache"
            prior.mkdir(parents=True)
            body = '{"type":"FeatureCollection","features":[{"id":7}]}'
            (prior / "zoning_qualifying_subdistricts.json").write_text(body, encoding="utf-8")
            cache = outputs / "new" / "cache"
            cache.mkdir(parents=True)
            pipe = self._pipe(outputs)
            with patch("scoring_pipeline.fetch_geojson_features") as fetch:
                path = pipe.download_expanded_zoning(cache)
            fetch.assert_not_called()
            self.assertEqual(path.read_text(encoding="utf-8"), body)

    def test_newest_prior_cache_wins(self):
        with TemporaryDirectory() as tmp:
            outputs = Path(tmp)
            older = outputs / "old" / "cache"
            newer = outputs / "new" / "cache"
            older.mkdir(parents=True)
            newer.mkdir(parents=True)
            old_file = older / "zoning_qualifying_subdistricts.json"
            new_file = newer / "zoning_qualifying_subdistricts.json"
            old_file.write_text("old", encoding="utf-8")
            new_file.write_text("new", encoding="utf-8")
            os.utime(old_file, (1_000_000_000, 1_000_000_000))
            os.utime(new_file, (1_700_000_000, 1_700_000_000))
            pipe = self._pipe(outputs)
            found = pipe.find_prior_cache_file("zoning_qualifying_subdistricts.json")
            self.assertEqual(found, new_file)

    def test_no_prior_cache_when_outputs_are_missing(self):
        pipe = self._pipe(Path("/tmp/parcel-analysis-outputs-missing"))
        self.assertIsNone(pipe.find_prior_cache_file("zoning_qualifying_subdistricts.json"))

    def test_download_calls_the_zoning_service_when_nothing_is_cached(self):
        with TemporaryDirectory() as tmp:
            outputs = Path(tmp) / "outputs"
            outputs.mkdir()
            cache = Path(tmp) / "cache"
            cache.mkdir()
            pipe = self._pipe(outputs)

            def fake_fetch(url, where, **kwargs):
                self.assertIn("Zoning_Subdistricts", url)
                self.assertIn("Dorchester Neighborhood", where)
                self.assertIn("East Boston Neighborhood", where)
                self.assertIn("'R1'", where)
                self.assertNotIn("2F-5000", where)
                return [helpers.zoning_feature("R2")]

            with patch("scoring_pipeline.fetch_geojson_features", side_effect=fake_fetch):
                path = pipe.download_expanded_zoning(cache)
            saved = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(saved["features"][0]["properties"]["Zoning_Subdistrict"], "R2")

    def test_mixed_use_cache_and_download(self):
        with TemporaryDirectory() as tmp:
            outputs = Path(tmp) / "outputs"
            outputs.mkdir()
            cache = Path(tmp) / "cache"
            cache.mkdir()
            pipe = self._pipe(outputs)
            cached = cache / "parcels_mixed_use.json"
            cached.write_text('{"features":[]}', encoding="utf-8")
            with patch("scoring_pipeline.fetch_geojson_features") as fetch:
                self.assertEqual(pipe.download_mixed_use_parcels(cache), cached)
            fetch.assert_not_called()

            cached.unlink()
            prior = outputs / "prev" / "cache"
            prior.mkdir(parents=True)
            (prior / "parcels_mixed_use.json").write_text('{"features":[1]}', encoding="utf-8")
            with patch("scoring_pipeline.fetch_geojson_features") as fetch:
                copied = pipe.download_mixed_use_parcels(cache)
            fetch.assert_not_called()
            self.assertIn("[1]", copied.read_text(encoding="utf-8"))

            copied.unlink()
            for child in outputs.iterdir():
                if child.is_dir():
                    import shutil
                    shutil.rmtree(child)

            def fake_fetch(url, where, **kwargs):
                self.assertIn("PROPERTY_ASSESSMENT", url)
                self.assertIn("DORCHESTER", where)
                self.assertIn("RES /COMMERCIAL USE", where)
                return [helpers.feature("MIX1", LU_DESC="RES /COMMERCIAL USE")]

            with patch("scoring_pipeline.fetch_geojson_features", side_effect=fake_fetch):
                path = pipe.download_mixed_use_parcels(cache)
            saved = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(saved["features"][0]["properties"]["MAP_PAR_ID"], "MIX1")


class LoadParcelsTests(unittest.TestCase):
    def test_missing_data_dir_json_exits(self):
        with TemporaryDirectory() as tmp:
            cfg = helpers.load_config()
            cfg.data_dir = Path(tmp)
            cfg.outputs_dir = Path(tmp) / "out"
            pipe = ScoringPipeline(cfg)
            with self.assertRaises(SystemExit) as caught:
                pipe.load_parcel_features(Path(tmp) / "cache")
            self.assertIn("Missing parcel cache", str(caught.exception))

    def test_city_filter_dedupe_and_mixed_use_merge(self):
        with TemporaryDirectory() as tmp:
            data = Path(tmp) / "data"
            data.mkdir()
            features = [
                helpers.feature("1", CITY="DORCHESTER"),
                helpers.feature("1", CITY="DORCHESTER", OWNER="DUP"),
                helpers.feature("2", CITY="BOSTON"),
                helpers.feature("3", CITY="ROXBURY"),
            ]
            (data / "b.json").write_text(
                json.dumps({"type": "FeatureCollection", "features": features[:2]}),
                encoding="utf-8",
            )
            (data / "a.json").write_text(
                json.dumps({"type": "FeatureCollection", "features": features[2:]}),
                encoding="utf-8",
            )
            cfg = helpers.load_config()
            cfg.data_dir = data
            cfg.outputs_dir = Path(tmp) / "out"
            pipe = ScoringPipeline(cfg)
            extra = helpers.feature("9", CITY="MATTAPAN", LU_DESC="RES /COMMERCIAL USE")
            duplicate = helpers.feature("3", CITY="ROXBURY", OWNER="FROM MIXED")
            outside = helpers.feature("8", CITY="CAMBRIDGE")

            def mixed(cache_dir: Path) -> Path:
                path = cache_dir / "parcels_mixed_use.json"
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(
                    json.dumps(
                        {
                            "type": "FeatureCollection",
                            "features": [extra, duplicate, outside],
                        }
                    ),
                    encoding="utf-8",
                )
                return path

            pipe.download_mixed_use_parcels = mixed
            loaded = pipe.load_parcel_features(Path(tmp) / "cache")
            ids = [f["properties"]["MAP_PAR_ID"] for f in loaded]
            # Files load in name order (a.json then b.json). Parcel 3 is first.
            # The duplicate id 1 is dropped. Boston and Cambridge are dropped.
            self.assertEqual(ids, ["3", "1", "9"])
            self.assertEqual(loaded[0]["properties"]["OWNER"], "JANE DOE")


class SpatialJoinTests(unittest.TestCase):
    def test_parcel_receives_the_containing_subdistrict(self):
        parcel = helpers.feature("1", geometry=helpers.square(0, 0, 0.01))
        zoning = [
            helpers.zoning_feature("R2", geometry=helpers.square(-1, -1, 3)),
        ]
        zones = ScoringPipeline.assign_zones([parcel], zoning)
        self.assertEqual(zones, [("R2", "Dorchester Neighborhood")])

    def test_larger_overlap_wins(self):
        parcel = helpers.feature("1", geometry=helpers.square(0, 0, 0.02))
        zoning = [
            helpers.zoning_feature("SMALL", "Roxbury Neighborhood", helpers.square(0, 0, 0.01)),
            helpers.zoning_feature("BIG", "Dorchester Neighborhood", helpers.square(-0.1, -0.1, 0.5)),
        ]
        zones = ScoringPipeline.assign_zones([parcel], zoning)
        self.assertEqual(zones[0][0], "BIG")
        self.assertEqual(zones[0][1], "Dorchester Neighborhood")

    def test_no_intersection_leaves_the_zone_blank(self):
        parcel = helpers.feature("1", geometry=helpers.square(10, 10, 0.01))
        zoning = [helpers.zoning_feature("R1", geometry=helpers.square(0, 0, 0.2))]
        self.assertEqual(ScoringPipeline.assign_zones([parcel], zoning), [(None, None)])

    def test_bad_and_empty_geometries_are_skipped(self):
        bad_parcel = {"geometry": {"type": "Polygon", "coordinates": "nope"}, "properties": {}}
        no_geom = {"properties": {}}
        empty_zone = {
            "geometry": {"type": "Polygon", "coordinates": []},
            "properties": {"Zoning_Subdistrict": "R1", "Zoning_District": "X"},
        }
        good = helpers.feature("1", geometry=helpers.square(0, 0, 0.01))
        zones = ScoringPipeline.assign_zones(
            [bad_parcel, no_geom, good],
            [empty_zone, helpers.zoning_feature("R2")],
        )
        self.assertEqual(zones[0], (None, None))
        self.assertEqual(zones[1], (None, None))
        self.assertEqual(zones[2][0], "R2")

    def test_zone_feature_without_geometry_is_ignored(self):
        parcel = helpers.feature("1")
        zoning = [{"properties": {"Zoning_Subdistrict": "R1"}}]
        self.assertEqual(ScoringPipeline.assign_zones([parcel], zoning), [(None, None)])


if __name__ == "__main__":
    unittest.main()
