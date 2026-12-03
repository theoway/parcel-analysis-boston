#!/usr/bin/env python3
"""
Boston parcel scoring pipeline (OOP orchestrator).

Single source of truth: config/settings.yml (thresholds, toggles, zones, lookups).
"""

from __future__ import annotations

import csv
import json
import re
import shutil
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from shapely.geometry import shape
from shapely.strtree import STRtree

from owners import OWNERS_CACHE_NAME, OwnerEnricher
from pipeline_config import PipelineConfig

ASSESSOR_QUERY_URL = (
    "https://gisportal.boston.gov/arcgis/rest/services/Assessing/"
    "PROPERTY_ASSESSMENT_PARCEL_JOIN_FY26/MapServer/0/query"
)
ZONING_QUERY_URL = (
    "https://gis.bostonplans.org/hosting/rest/services/"
    "Zoning_Subdistricts_Data/FeatureServer/0/query"
)
SALES_QUERY_URL = (
    "https://gisportal.boston.gov/arcgis/rest/services/Assessing/"
    "properties_boston_gov/FeatureServer/11/query"
)

FOLDED_3F = frozenset(
    {"3F-4000", "3F-5000", "3F-6000", "3F-7000", "3F-D-3000", "3F-D-4000"}
)
F3D2000 = frozenset({"3F-D-2000", "3F-D_2000"})
MFR_FAMILY = frozenset({"MFR", "MFR/LS"}) | FOLDED_3F
EB_ZONES = frozenset({"EBR-3", "EBR-4"})

OUTPUT_COLUMNS = [
    "parcel_id",
    "property_address",
    "neighborhood",
    "verified_zoning_subdistrict",
    "current_use",
    "lot_size_sf",
    "building_sqft",
    "year_built",
    "last_sale_date",
    "last_sale_price_display",
    "owner_name",
    "owner_mailing_address",
    "owner_mailing_different",
    "lot_to_building_ratio",
    "tier",
    "tier_reasons",
    "rule_lane",
    "owner_type",
    "multi_property_flag",
    "hold_duration_years",
    "flags",
]

# Client-facing delivery columns (Jack format from phase-0.1 delivery_tier_*.csv)
DELIVERY_COLUMNS = [
    "Parcel ID",
    "Property Address",
    "Neighborhood",
    "Verified Zoning Subdistrict",
    "Current Use",
    "Lot Size (sq ft)",
    "Building Sq Ft",
    "Year Built",
    "Last Sale Date",
    "Last Sale Price",
    "Owner Name",
    "Owner Mailing Address",
    "Owner-Mailing-Different (Y/N)",
    "Lot-to-Building Ratio",
    "Verified",
    "Multi-property flag",
    "Hold duration",
]

PARCEL_PORTAL_URL = "https://properties.boston.gov/#/details?parcelId={parcel_id}"


def normalize_text(value: Any) -> str:
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value).strip().upper())


def mailing_line(props: dict) -> str:
    street = props.get("MAIL_STREET_ADDRESS") or ""
    city = props.get("MAIL_CITY") or ""
    state = props.get("MAIL_STATE") or ""
    zip_code = props.get("MAIL_ZIP_CODE") or ""
    parts = [
        street.strip(),
        f"{city.strip()}, {state.strip()} {zip_code.strip()}".strip(" ,"),
    ]
    return ", ".join(p for p in parts if p)


def classify_owner(owner: str, keywords: List[Tuple[str, str, str]]) -> str:
    text = normalize_text(owner)
    if not text:
        return "Individual"
    for owner_type in ("Institutional", "Trust-Estate", "Investor"):
        for otype, keyword, match_type in keywords:
            if otype != owner_type:
                continue
            if match_type == "word":
                if re.search(rf"\b{re.escape(keyword)}\b", text):
                    return owner_type
            elif keyword in text:
                return owner_type
    return "Individual"


def to_float(v) -> Optional[float]:
    if v is None or v == "":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def format_sale_date(raw) -> Optional[str]:
    if raw is None or raw == "":
        return None
    if isinstance(raw, str):
        return raw[:10] if len(raw) >= 10 else raw
    if isinstance(raw, (int, float)) and raw:
        return datetime.fromtimestamp(raw / 1000, tz=timezone.utc).strftime("%Y-%m-%d")
    return None


def months_between(sale_date: Optional[str], ref: datetime) -> Optional[float]:
    if not sale_date:
        return None
    try:
        dt = datetime.strptime(sale_date[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    return (ref - dt).days / 30.4375


def hold_years(sale_date: Optional[str], reference_year: int) -> Optional[float]:
    if not sale_date:
        return None
    try:
        year = int(sale_date[:4])
    except ValueError:
        return None
    return float(reference_year - year)


def is_non_market(price: Optional[float], total_value: Optional[float], thr: dict) -> bool:
    if price is None:
        return False
    if price < thr["non_market_price_max"]:
        return True
    if total_value and total_value > 0 and price < thr["non_market_assessed_pct"] * total_value:
        return True
    return False


def tier_rank(t: str) -> int:
    return {"C": 0, "B": 1, "A": 2}.get(t, 0)


def bump_tier(t: str) -> str:
    return {0: "C", 1: "B", 2: "A"}[min(2, tier_rank(t) + 1)]


def write_csv(path: Path, rows: List[dict], extra_cols: Optional[List[str]] = None) -> None:
    cols = list(OUTPUT_COLUMNS)
    if extra_cols:
        for c in extra_cols:
            if c not in cols:
                cols.append(c)
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow(r)


def row_to_delivery(row: dict) -> dict:
    """Map internal tier row → client delivery columns."""
    pid = str(row.get("parcel_id") or "").strip()
    hold = row.get("hold_duration_years")
    if hold is None or hold == "":
        hold_out = ""
    else:
        try:
            hold_out = str(int(float(hold)))
        except (TypeError, ValueError):
            hold_out = str(hold)
    return {
        "Parcel ID": pid,
        "Property Address": row.get("property_address") or "",
        "Neighborhood": row.get("neighborhood") or "",
        "Verified Zoning Subdistrict": row.get("verified_zoning_subdistrict") or "",
        "Current Use": row.get("current_use") or "",
        "Lot Size (sq ft)": row.get("lot_size_sf") or "",
        "Building Sq Ft": row.get("building_sqft") or "",
        "Year Built": row.get("year_built") or "",
        "Last Sale Date": row.get("last_sale_date") or "",
        "Last Sale Price": row.get("last_sale_price_display") or "",
        "Owner Name": row.get("owner_name") or "",
        "Owner Mailing Address": row.get("owner_mailing_address") or "",
        "Owner-Mailing-Different (Y/N)": row.get("owner_mailing_different") or "",
        "Lot-to-Building Ratio": row.get("lot_to_building_ratio") or "",
        "Verified": PARCEL_PORTAL_URL.format(parcel_id=pid) if pid else "",
        "Multi-property flag": row.get("multi_property_flag") or "",
        "Hold duration": hold_out,
    }


def write_delivery_csv(path: Path, rows: List[dict]) -> None:
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=DELIVERY_COLUMNS, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow(row_to_delivery(r))


def write_output_tier_csvs(run_dir: Path, tier_rows: Dict[str, List[dict]]) -> None:
    """Always emit client-facing output_tier_{a,b,c}.csv alongside internal tier_*.csv."""
    for key, fname in (("A", "output_tier_a.csv"), ("B", "output_tier_b.csv"), ("C", "output_tier_c.csv")):
        write_delivery_csv(run_dir / fname, tier_rows.get(key) or [])


def format_output_tiers_from_run(run_dir: Path) -> Dict[str, int]:
    """Rebuild output_tier_*.csv from existing internal tier_*.csv (no rescore)."""
    counts: Dict[str, int] = {}
    tier_rows: Dict[str, List[dict]] = {}
    for key, src in (("A", "tier_a.csv"), ("B", "tier_b.csv"), ("C", "tier_c.csv")):
        path = run_dir / src
        if not path.exists():
            tier_rows[key] = []
            counts[key] = 0
            continue
        with path.open(encoding="utf-8", newline="") as f:
            rows = list(csv.DictReader(f))
        tier_rows[key] = rows
        counts[key] = len(rows)
    write_output_tier_csvs(run_dir, tier_rows)
    return counts


def fetch_geojson_features(
    query_url: str,
    where: str,
    out_fields: str = "*",
    page_size: int = 2000,
    return_geometry: bool = True,
) -> List[dict]:
    features: List[dict] = []
    offset = 0
    while True:
        params = {
            "where": where,
            "outFields": out_fields,
            "returnGeometry": "true" if return_geometry else "false",
            "outSR": "4326",
            "f": "geojson",
            "resultRecordCount": str(page_size),
            "resultOffset": str(offset),
        }
        url = query_url + "?" + urllib.parse.urlencode(params, safe="':(),")
        with urllib.request.urlopen(url, timeout=180) as resp:
            data = json.loads(resp.read().decode())
        batch = data.get("features", [])
        if not batch:
            break
        features.extend(batch)
        print(f"  fetched {len(batch)} (total {len(features)})")
        if len(batch) < page_size:
            break
        offset += page_size
    return features


class ScoringPipeline:
    """Qualify, enrich, tier, and write Boston parcel screening outputs."""

    def __init__(self, cfg: PipelineConfig):
        self.cfg = cfg
        self.owners = OwnerEnricher()
        self.thr = cfg.thresholds

    # --- qualification / scoring -------------------------------------------------

    def is_mfr_family_zone(self, zone: str) -> bool:
        mfr_zones = set((self.cfg.lanes.get("MFR") or {}).get("zones") or [])
        if mfr_zones:
            return zone in mfr_zones
        return zone in MFR_FAMILY or (zone.startswith("3F-") and zone not in F3D2000)

    def qualify_lane(
        self,
        zone: str,
        lu_desc: str,
        land_sf: Optional[float],
    ) -> Optional[str]:
        if lu_desc in self.cfg.global_exclude_lu:
            return None
        if not zone:
            return None

        lanes = self.cfg.lanes
        thr = self.thr
        eb_allow = self.cfg.eb_allow_vacant
        structural = self.cfg.structural_lane_ids()

        def zone_in(lane_id: str) -> bool:
            return zone in set(lanes.get(lane_id, {}).get("zones") or [])

        def lu_in(lane_id: str) -> bool:
            return lu_desc in set(lanes.get(lane_id, {}).get("lu_desc") or [])

        if lu_desc in self.cfg.mixed_use_lu:
            for lane_id in structural:
                if not zone_in(lane_id):
                    continue
                if lane_id == "3F-D-2000" and (
                    land_sf is None or land_sf < thr["f3d2000_min_lot_sf"]
                ):
                    continue
                return "MIXED_USE"
            return None

        candidates: List[str] = []
        for lane_id in structural:
            if not zone_in(lane_id) or not lu_in(lane_id):
                continue
            if lane_id == "3F-D-2000" and (
                land_sf is None or land_sf < thr["f3d2000_min_lot_sf"]
            ):
                continue
            if lane_id == "EB3_EB4" and not eb_allow and lu_desc in self.cfg.vacant_lu:
                continue
            candidates.append(lane_id)

        if not candidates:
            return None

        lane = candidates[0]
        ll_zones = set((lanes.get("LARGE_LOT") or {}).get("zones") or [])
        if (
            land_sf is not None
            and land_sf > thr["large_lot_sf"]
            and zone in ll_zones
            and lane in {"R2", "MFR", "3F-D-2000"}
        ):
            return "LARGE_LOT"
        return lane

    def score_parcel(
        self,
        props: dict,
        zone: str,
        lane: str,
        owner_type: str,
        clean_absentee: bool,
        adjacent_lot: bool,
        sale_date: Optional[str],
        sale_price: Optional[float],
        now: datetime,
    ) -> dict:
        thr = self.thr
        notes: List[str] = [f"QUAL:{lane}", "START:B"]
        flags: List[str] = []
        tier = "B"

        land_sf = to_float(props.get("LAND_SF"))
        gross = to_float(props.get("GROSS_AREA"))
        lu = props.get("LU_DESC") or ""
        vacant = lu in self.cfg.vacant_lu
        ratio = None
        if not vacant and gross and gross > 0 and land_sf is not None:
            ratio = land_sf / gross

        size_ok = False
        size_bits = []
        if land_sf is not None and land_sf >= thr["promote_lot_sf"]:
            size_ok = True
            size_bits.append(f"lot>={int(thr['promote_lot_sf'])}")
        if ratio is not None and ratio >= thr["promote_ratio"] and not vacant:
            size_ok = True
            size_bits.append(f"ratio>={thr['promote_ratio']}")
        if (
            land_sf is not None
            and land_sf >= thr["promote_mfr_lot_sf"]
            and self.is_mfr_family_zone(zone)
        ):
            size_ok = True
            size_bits.append(f"mfr_lot>={int(thr['promote_mfr_lot_sf'])}")

        owner_ok = owner_type in {"Individual", "Trust-Estate"}
        promote = size_ok and clean_absentee and owner_ok
        if promote:
            tier = "A"
            notes.append(
                "PROMOTE_A:" + ";".join(size_bits + ["clean_absentee", owner_type])
            )
        else:
            fail = []
            if not size_ok:
                fail.append("size/ratio_not_met")
            if not clean_absentee:
                fail.append("not_clean_absentee")
            if not owner_ok:
                fail.append(f"owner={owner_type}")
            notes.append("PROMOTE_A:SKIP:" + ";".join(fail))

        if owner_type == "Trust-Estate":
            before = tier
            tier = bump_tier(tier)
            notes.append(f"TRUST_BUMP:{before}->{tier}")

        hy = hold_years(sale_date, int(thr["reference_year"]))
        if hy is None:
            notes.append("HOLD_BUMP:SKIP:null_sale_date")
        elif hy >= thr["hold_bump_years"]:
            before = tier
            tier = bump_tier(tier)
            notes.append(f"HOLD_BUMP:{before}->{tier}:hold_years={hy:.0f}")
        else:
            notes.append(f"HOLD_BUMP:SKIP:hold_years={hy:.0f}")

        if tier == "A" and not clean_absentee:
            notes.append("A_GATE:A->B:not_clean_absentee")
            tier = "B"

        demotes: List[str] = []
        if (
            land_sf is not None
            and land_sf < thr["demote_small_lot_sf"]
            and zone not in EB_ZONES
        ):
            demotes.append("SMALL_LOT")
        if adjacent_lot:
            demotes.append("ADJACENT_LOT")
        months = months_between(sale_date, now)
        if (
            owner_type == "Investor"
            and months is not None
            and months <= thr["investor_recent_months"]
        ):
            demotes.append("RECENT_INVESTOR")
            flags.append("recent investor purchase")
        if lu in self.cfg.mixed_use_lu or lane == "MIXED_USE":
            demotes.append("MIXED_USE")

        non_market = is_non_market(sale_price, to_float(props.get("TOTAL_VALUE")), thr)
        positive = False
        if size_ok:
            positive = True
        if owner_type == "Trust-Estate":
            positive = True
        if hy is not None and hy >= thr["hold_bump_years"]:
            positive = True
        if clean_absentee and owner_ok:
            positive = True
        if non_market and not positive:
            demotes.append("NON_MARKET_NO_SIGNAL")
            flags.append("non-market transfer")
        elif non_market:
            flags.append("non-market transfer")
            notes.append("NON_MARKET:has_positive_signal")

        if demotes:
            notes.append("DEMOTE_C:" + ";".join(demotes))
            for d in demotes:
                if d == "ADJACENT_LOT":
                    flags.append("adjacent-lot owner")
                elif d == "SMALL_LOT":
                    flags.append("small lot")
                elif d == "MIXED_USE":
                    flags.append("mixed use")
                elif d == "NON_MARKET_NO_SIGNAL":
                    flags.append("non-market no positive signal")
            tier = "C"

        ratio_display = ""
        if not vacant and gross and gross > 0 and land_sf is not None:
            ratio_display = round(land_sf / gross, 4)

        current_use = self.cfg.current_use_labels.get(lu, lu)
        return {
            "tier": tier,
            "tier_reasons": " | ".join(notes),
            "flags": ";".join(dict.fromkeys(flags)),
            "lot_to_building_ratio": ratio_display,
            "current_use": current_use,
            "hold_duration_years": "" if hy is None else round(hy, 1),
            "non_market": non_market,
            "sale_price": sale_price,
        }

    def analyze_absentee(self, props: dict) -> Tuple[bool, bool, List[str]]:
        from address_normalize import analyze_absentee_normalized

        return analyze_absentee_normalized(
            props.get("FULL_ADDRESS"),
            props.get("MAIL_STREET_ADDRESS"),
            suffix_map=self.cfg.suffix_map,
            adjacent_delta=int(self.thr["adjacent_house_number_delta"]),
        )

    # --- geo / cache -------------------------------------------------------------

    def find_prior_cache_file(self, name: str) -> Optional[Path]:
        outputs = self.cfg.outputs_dir
        if not outputs.exists():
            return None
        candidates = sorted(
            outputs.glob(f"*/cache/{name}"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        return candidates[0] if candidates else None

    def collect_qualifying_zones(self) -> List[str]:
        zones = set(self.cfg.all_included_zones())
        zones |= {"EBR-3", "EBR-4"}
        return sorted(zones)

    def download_expanded_zoning(self, cache_dir: Path) -> Path:
        out = cache_dir / "zoning_qualifying_subdistricts.json"
        if out.exists():
            print(f"Using cached zoning: {out}")
            return out
        prior = self.find_prior_cache_file("zoning_qualifying_subdistricts.json")
        if prior:
            out.write_bytes(prior.read_bytes())
            print(f"Reused prior zoning cache: {prior}")
            return out
        zones = self.collect_qualifying_zones()
        districts = (
            "Greater Mattapan Neighborhood",
            "Roxbury Neighborhood",
            "Dorchester Neighborhood",
            "Roslindale Neighborhood",
            "Hyde Park Neighborhood",
            "East Boston Neighborhood",
        )
        dlist = ", ".join(f"'{d}'" for d in districts)
        zlist = ", ".join(f"'{z}'" for z in zones)
        where = f"Zoning_District IN ({dlist}) AND Zoning_Subdistrict IN ({zlist})"
        print("Downloading expanded zoning polygons...")
        print(f"  {len(zones)} codes")
        features = fetch_geojson_features(
            ZONING_QUERY_URL,
            where,
            out_fields="Zoning_Subdistrict,Zoning_District,OBJECTID",
        )
        out.write_text(
            json.dumps({"type": "FeatureCollection", "features": features}),
            encoding="utf-8",
        )
        print(f"Wrote {len(features)} zoning features -> {out}")
        return out

    def download_mixed_use_parcels(self, cache_dir: Path) -> Path:
        out = cache_dir / "parcels_mixed_use.json"
        if out.exists():
            print(f"Using cached mixed-use parcels: {out}")
            return out
        prior = self.find_prior_cache_file("parcels_mixed_use.json")
        if prior:
            out.write_bytes(prior.read_bytes())
            print(f"Reused prior mixed-use cache: {prior}")
            return out
        cities = ", ".join(f"'{c}'" for c in self.cfg.cities)
        lus = ", ".join(f"'{x}'" for x in sorted(self.cfg.mixed_use_lu))
        where = f"CITY IN ({cities}) AND LU_DESC IN ({lus})"
        print("Downloading mixed-use parcels...")
        features = fetch_geojson_features(ASSESSOR_QUERY_URL, where, out_fields="*")
        out.write_text(
            json.dumps({"type": "FeatureCollection", "features": features}),
            encoding="utf-8",
        )
        print(f"Wrote {len(features)} mixed-use parcels -> {out}")
        return out

    def load_parcel_features(self, cache_dir: Path) -> List[dict]:
        """Load every parcel FeatureCollection JSON under data/.

        Dev checkouts ship data/01_mock_parcels_residential_100.json. Extra
        assessor extracts dropped in data/ are included too; parcel ids dedupe.
        """
        paths = sorted(p for p in self.cfg.data_dir.glob("*.json") if p.is_file())
        if not paths:
            raise SystemExit(
                "Missing parcel cache: no .json FeatureCollection under "
                f"{self.cfg.data_dir}"
            )
        features: List[dict] = []
        seen = set()
        for path in paths:
            print(f"Loading parcels {path.name}")
            data = json.loads(path.read_text(encoding="utf-8"))
            for f in data["features"]:
                props = f.get("properties") or {}
                if props.get("CITY") not in self.cfg.cities:
                    continue
                pid = str(props.get("MAP_PAR_ID") or props.get("PID") or "")
                if pid and pid in seen:
                    continue
                if pid:
                    seen.add(pid)
                features.append(f)

        mixed_path = self.download_mixed_use_parcels(cache_dir)
        mixed = json.loads(mixed_path.read_text(encoding="utf-8"))
        for f in mixed["features"]:
            props = f.get("properties") or {}
            if props.get("CITY") not in self.cfg.cities:
                continue
            pid = str(props.get("MAP_PAR_ID") or props.get("PID") or "")
            if pid and pid in seen:
                continue
            if pid:
                seen.add(pid)
            features.append(f)
        print(f"Total unique parcels: {len(features)}")
        return features

    @staticmethod
    def assign_zones(
        parcel_features: List[dict], zoning_features: List[dict]
    ) -> List[Tuple[Optional[str], Optional[str]]]:
        zone_geoms = []
        zone_meta = []
        for zf in zoning_features:
            try:
                geom = shape(zf["geometry"])
                if geom.is_empty:
                    continue
                props = zf.get("properties") or {}
                zone_geoms.append(geom)
                zone_meta.append(
                    (props.get("Zoning_Subdistrict"), props.get("Zoning_District"))
                )
            except Exception:
                continue
        tree = STRtree(zone_geoms)
        results: List[Tuple[Optional[str], Optional[str]]] = []
        for pf in parcel_features:
            try:
                parcel_geom = shape(pf["geometry"])
            except Exception:
                results.append((None, None))
                continue
            if parcel_geom.is_empty:
                results.append((None, None))
                continue
            candidates = tree.query(parcel_geom)
            best_area = 0.0
            best = (None, None)
            for idx in candidates:
                zg = zone_geoms[idx]
                if not parcel_geom.intersects(zg):
                    continue
                area = parcel_geom.intersection(zg).area
                if area > best_area:
                    best_area = area
                    best = zone_meta[idx]
            results.append(best)
        return results

    def fetch_sales(self, parcel_ids: List[str]) -> Dict[str, dict]:
        sales: Dict[str, dict] = {}
        chunk_size = 50
        for i in range(0, len(parcel_ids), chunk_size):
            chunk = parcel_ids[i : i + chunk_size]
            id_list = ", ".join(f"'{pid}'" for pid in chunk)
            where = f"parcel_id IN ({id_list})"
            params = {
                "where": where,
                "outFields": "parcel_id,latest_sales_date,latest_sales_price",
                "returnGeometry": "false",
                "f": "json",
            }
            url = SALES_QUERY_URL + "?" + urllib.parse.urlencode(params)
            try:
                with urllib.request.urlopen(url, timeout=90) as resp:
                    data = json.loads(resp.read().decode())
            except Exception as exc:
                print(f"  sales fetch warning: {exc}")
                continue
            for feat in data.get("features", []):
                attrs = feat.get("attributes") or {}
                pid = str(attrs.get("parcel_id", ""))
                if pid:
                    sales[pid] = attrs
            if (i // chunk_size) % 20 == 0:
                print(
                    f"  sales progress {min(i + chunk_size, len(parcel_ids))}/{len(parcel_ids)}"
                )
        return sales

    @staticmethod
    def load_zone_map_from_join_cache(join_csv: Path) -> Dict[str, str]:
        zone_map: Dict[str, str] = {}
        with join_csv.open(encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                pid = (row.get("parcel_id") or "").strip()
                zone = (row.get("verified_zoning_subdistrict") or "").strip()
                if pid and zone:
                    zone_map[pid] = zone
        return zone_map

    @staticmethod
    def load_sales_map_from_prior_scored(prior_run: Path) -> Dict[str, dict]:
        sales: Dict[str, dict] = {}
        for name in ("cache/04_tier_scored.csv", "excluded.csv"):
            path = prior_run / name
            if not path.exists():
                continue
            with path.open(encoding="utf-8", newline="") as f:
                for row in csv.DictReader(f):
                    pid = (row.get("parcel_id") or "").strip()
                    if not pid or pid in sales:
                        continue
                    sdate = (row.get("last_sale_date") or "").strip() or None
                    raw = (row.get("last_sale_price_display") or "").strip()
                    price = None
                    if raw == "non-market transfer":
                        price = 0.0
                    elif raw.startswith("combined:"):
                        m = re.search(r"\$([0-9,]+)", raw)
                        if m:
                            try:
                                price = float(m.group(1).replace(",", ""))
                            except ValueError:
                                price = None
                    elif raw:
                        try:
                            price = float(raw.replace(",", ""))
                        except ValueError:
                            price = None
                    sales[pid] = {
                        "parcel_id": pid,
                        "latest_sales_date": sdate,
                        "latest_sales_price": price,
                    }
        return sales

    # --- tiering / outputs -------------------------------------------------------

    def run_tiering(
        self,
        *,
        run_dir: Path,
        cache_dir: Path,
        parcels: List[dict],
        zone_by_pid: Dict[str, Tuple[Optional[str], Optional[str]]],
        sales_map: Dict[str, dict],
        reuse_note: str,
        do_dedupe: bool = False,
        dedupe_against: Optional[List[Path]] = None,
        owners_prior: Optional[Path] = None,
        refresh_owners: bool = False,
    ) -> dict:
        now = datetime.now(timezone.utc)
        thr = self.thr

        settings_src = self.cfg.settings_path
        if settings_src.exists():
            shutil.copy2(settings_src, cache_dir / "settings_used.yml")

        qualified = []
        for feat in parcels:
            props = feat.get("properties") or {}
            pid = str(props.get("MAP_PAR_ID") or props.get("PID") or "")
            zone_sub, _zone_dist = zone_by_pid.get(pid, (None, None))
            if not zone_sub:
                continue
            lu = props.get("LU_DESC") or ""
            land_sf = to_float(props.get("LAND_SF"))
            lane = self.qualify_lane(zone_sub, lu, land_sf)
            if not lane:
                continue
            qualified.append((feat, zone_sub, lane))
        print(f"Qualified parcels: {len(qualified)}")

        qual_pids = [
            str(
                (feat.get("properties") or {}).get("MAP_PAR_ID")
                or (feat.get("properties") or {}).get("PID")
                or ""
            )
            for feat, _zone, _lane in qualified
        ]
        qual_pids = [pid for pid in qual_pids if pid]

        owners_map = self.owners.resolve(
            qual_pids,
            cache_path=cache_dir / OWNERS_CACHE_NAME,
            prior_cache=(owners_prior / "cache" / OWNERS_CACHE_NAME)
            if owners_prior
            else None,
            refresh=refresh_owners,
            output_columns=OUTPUT_COLUMNS,
        )
        print(f"Enriched owner names: {len(owners_map)}")

        records = []
        for feat, zone_sub, lane in qualified:
            props = feat.get("properties") or {}
            pid = str(props.get("MAP_PAR_ID") or props.get("PID") or "")
            owner = self.owners.resolve_name(props, owners_map, pid)
            owner_type = classify_owner(owner, self.cfg.owner_keywords)
            clean_abs, adjacent, abs_notes = self.analyze_absentee(props)
            records.append(
                {
                    "feat": feat,
                    "props": props,
                    "zone": zone_sub,
                    "lane": lane,
                    "owner": owner,
                    "owner_type": owner_type,
                    "clean_absentee": clean_abs,
                    "adjacent_lot": adjacent,
                    "abs_notes": abs_notes,
                    "parcel_id": pid,
                    "owner_norm": normalize_text(owner),
                }
            )

        excluded = [r for r in records if r["owner_type"] == "Institutional"]
        scored_pool = [r for r in records if r["owner_type"] != "Institutional"]
        print(f"Excluded institutional: {len(excluded)}; remaining: {len(scored_pool)}")

        owner_counts = Counter(r["owner_norm"] for r in scored_pool if r["owner_norm"])
        for r in scored_pool:
            r["multi"] = owner_counts[r["owner_norm"]] >= 2 if r["owner_norm"] else False

        bulk_groups: Dict[Tuple[str, str, float], List[str]] = defaultdict(list)
        for r in scored_pool:
            sale = sales_map.get(r["parcel_id"]) or {}
            sdate = format_sale_date(sale.get("latest_sales_date"))
            sprice = to_float(sale.get("latest_sales_price"))
            if r["owner_norm"] and sdate and sprice is not None:
                bulk_groups[(r["owner_norm"], sdate, sprice)].append(r["parcel_id"])

        bulk_display: Dict[str, str] = {}
        for (_owner, _sdate, sprice), pids in bulk_groups.items():
            if len(pids) >= 2:
                txt = f"combined: ${sprice:,.0f} ({len(pids)} parcels)"
                for pid in pids:
                    bulk_display[pid] = txt

        use_labels = self.cfg.current_use_labels
        tier_rows: Dict[str, List[dict]] = {"A": [], "B": [], "C": []}
        for r in scored_pool:
            props = r["props"]
            sale = sales_map.get(r["parcel_id"]) or {}
            sdate = format_sale_date(sale.get("latest_sales_date"))
            sprice = to_float(sale.get("latest_sales_price"))
            scored = self.score_parcel(
                props,
                r["zone"],
                r["lane"],
                r["owner_type"],
                r["clean_absentee"],
                r["adjacent_lot"],
                sdate,
                sprice,
                now,
            )
            if r["abs_notes"]:
                scored["tier_reasons"] += " | ABS:" + ";".join(r["abs_notes"])

            if scored["non_market"]:
                price_display = "non-market transfer"
            elif r["parcel_id"] in bulk_display:
                price_display = bulk_display[r["parcel_id"]]
            elif sprice is None:
                price_display = ""
            else:
                price_display = f"{sprice:,.0f}"

            row = {
                "parcel_id": r["parcel_id"],
                "property_address": props.get("FULL_ADDRESS") or "",
                "neighborhood": props.get("CITY") or "",
                "verified_zoning_subdistrict": r["zone"],
                "current_use": scored["current_use"],
                "lot_size_sf": props.get("LAND_SF") or "",
                "building_sqft": props.get("GROSS_AREA") or "",
                "year_built": props.get("YR_BUILT") or "",
                "last_sale_date": sdate or "",
                "last_sale_price_display": price_display,
                "owner_name": r.get("owner") or props.get("OWNER") or "",
                "owner_mailing_address": mailing_line(props),
                "owner_mailing_different": "Y"
                if r["clean_absentee"] or r["adjacent_lot"]
                else "N",
                "lot_to_building_ratio": scored["lot_to_building_ratio"],
                "tier": scored["tier"],
                "tier_reasons": scored["tier_reasons"],
                "rule_lane": r["lane"],
                "owner_type": r["owner_type"],
                "multi_property_flag": "Y" if r["multi"] else "N",
                "hold_duration_years": scored["hold_duration_years"],
                "flags": scored["flags"],
            }
            tier_rows[scored["tier"]].append(row)

        excluded_out = []
        for r in excluded:
            props = r["props"]
            sale = sales_map.get(r["parcel_id"]) or {}
            sdate = format_sale_date(sale.get("latest_sales_date"))
            sprice = to_float(sale.get("latest_sales_price"))
            excluded_out.append(
                {
                    "parcel_id": r["parcel_id"],
                    "property_address": props.get("FULL_ADDRESS") or "",
                    "neighborhood": props.get("CITY") or "",
                    "verified_zoning_subdistrict": r["zone"],
                    "current_use": use_labels.get(
                        props.get("LU_DESC") or "", props.get("LU_DESC") or ""
                    ),
                    "lot_size_sf": props.get("LAND_SF") or "",
                    "building_sqft": props.get("GROSS_AREA") or "",
                    "year_built": props.get("YR_BUILT") or "",
                    "last_sale_date": sdate or "",
                    "last_sale_price_display": ""
                    if sprice is None
                    else f"{sprice:,.0f}",
                    "owner_name": r.get("owner") or props.get("OWNER") or "",
                    "owner_mailing_address": mailing_line(props),
                    "owner_mailing_different": "",
                    "lot_to_building_ratio": "",
                    "tier": "",
                    "tier_reasons": f"EXCL:institutional | QUAL:{r['lane']}",
                    "rule_lane": r["lane"],
                    "owner_type": r["owner_type"],
                    "multi_property_flag": "",
                    "hold_duration_years": "",
                    "flags": "institutional_owner",
                    "exclusion_reason": "institutional_owner",
                }
            )

        for t in tier_rows:
            tier_rows[t].sort(
                key=lambda r: (
                    r["neighborhood"],
                    r["rule_lane"],
                    -(to_float(r["lot_size_sf"]) or 0),
                )
            )

        write_csv(run_dir / "tier_a.csv", tier_rows["A"])
        write_csv(run_dir / "tier_b.csv", tier_rows["B"])
        write_csv(run_dir / "tier_c.csv", tier_rows["C"])
        write_csv(run_dir / "excluded.csv", excluded_out, extra_cols=["exclusion_reason"])
        write_output_tier_csvs(run_dir, tier_rows)

        all_scored = tier_rows["A"] + tier_rows["B"] + tier_rows["C"]
        write_csv(cache_dir / "04_tier_scored.csv", all_scored)
        write_csv(
            cache_dir / "02_qualified_pool.csv",
            [
                {
                    **{c: "" for c in OUTPUT_COLUMNS},
                    "parcel_id": r["parcel_id"],
                    "neighborhood": r["props"].get("CITY") or "",
                    "verified_zoning_subdistrict": r["zone"],
                    "rule_lane": r["lane"],
                    "owner_type": r["owner_type"],
                    "owner_name": r.get("owner") or r["props"].get("OWNER") or "",
                }
                for r in records
            ],
        )

        dedupe_info: Dict[str, Any] = {}
        if do_dedupe:
            dedupe_info = self.write_dedupe_outputs(
                run_dir=run_dir,
                tier_rows=tier_rows,
                excluded_out=excluded_out,
                against=dedupe_against,
            )

        a_gate_n = sum(
            1 for r in all_scored if "A_GATE:" in (r.get("tier_reasons") or "")
        )
        manifest = {
            "run_id": run_dir.name,
            "generated_at_local": datetime.now().isoformat(timespec="seconds"),
            "rule_set": "settings.yml SoT + A_GATE + current_owners enrichment",
            "settings_path": str(self.cfg.settings_path),
            "eb_allow_vacant": self.cfg.eb_allow_vacant,
            "no_count_limit": True,
            "reuse": reuse_note,
            "dedupe": dedupe_info or False,
            "counts": {
                "input_parcels": len(parcels),
                "qualified": len(records),
                "owner_names_enriched": len(owners_map),
                "tier_a": len(tier_rows["A"]),
                "tier_b": len(tier_rows["B"]),
                "tier_c": len(tier_rows["C"]),
                "excluded_institutional": len(excluded_out),
                "a_gate_caps": a_gate_n,
            },
            "note": "Pipeline emits full A/B/C pools; operator handpicks Stage 1 list of 15 from A+B.",
        }
        (cache_dir / "run_manifest.json").write_text(
            json.dumps(manifest, indent=2), encoding="utf-8"
        )
        print(json.dumps(manifest["counts"], indent=2))
        if dedupe_info:
            print("dedupe:", json.dumps(dedupe_info.get("new_counts", {}), indent=2))
        print(f"Done -> {run_dir}")
        return manifest

    def load_seen_parcel_ids(self, baselines: List[Path]) -> Tuple[Set[str], List[str]]:
        seen: Set[str] = set()
        used: List[str] = []
        for base in baselines:
            if not base.exists():
                continue
            used.append(str(base))
            if base.name == "_history" or (base / "seen_parcel_ids.txt").exists():
                hf = base / "seen_parcel_ids.txt"
                if hf.exists():
                    for line in hf.read_text(encoding="utf-8").splitlines():
                        pid = line.strip()
                        if pid:
                            seen.add(pid)
                    continue
            for name in ("tier_a.csv", "tier_b.csv", "tier_c.csv", "excluded.csv"):
                path = base / name
                if not path.exists():
                    continue
                with path.open(encoding="utf-8", newline="") as f:
                    for row in csv.DictReader(f):
                        pid = (row.get("parcel_id") or "").strip()
                        if pid:
                            seen.add(pid)
        return seen, used

    def write_dedupe_outputs(
        self,
        *,
        run_dir: Path,
        tier_rows: Dict[str, List[dict]],
        excluded_out: List[dict],
        against: Optional[List[Path]],
    ) -> dict:
        outputs = self.cfg.outputs_dir
        if against:
            baselines = against
        else:
            baselines = []
            hist = outputs / "_history"
            if hist.exists():
                baselines.append(hist)
            for p in sorted(outputs.iterdir()):
                if not p.is_dir():
                    continue
                if p.name in {run_dir.name, "_history"}:
                    continue
                if (p / "tier_a.csv").exists() or (p / "excluded.csv").exists():
                    baselines.append(p)

        seen, used = self.load_seen_parcel_ids(baselines)
        out_dir = run_dir / "new_unique"
        out_dir.mkdir(parents=True, exist_ok=True)

        new_counts: Dict[str, int] = {}
        all_new: List[dict] = []

        def filter_new(rows: List[dict], tier_label: str) -> List[dict]:
            kept = []
            for r in rows:
                pid = str(r.get("parcel_id") or "")
                if pid and pid not in seen:
                    row = dict(r)
                    row["tier"] = (
                        tier_label if tier_label != "EXCL" else (row.get("tier") or "EXCL")
                    )
                    kept.append(row)
            return kept

        for key, label, fname in (
            ("A", "A", "tier_a_new.csv"),
            ("B", "B", "tier_b_new.csv"),
            ("C", "C", "tier_c_new.csv"),
        ):
            rows = filter_new(tier_rows.get(key) or [], label)
            write_csv(out_dir / fname, rows)
            new_counts[f"tier_{key.lower()}_new"] = len(rows)
            all_new.extend(rows)

        excl_new = filter_new(excluded_out, "EXCL")
        write_csv(out_dir / "excluded_new.csv", excl_new, extra_cols=["exclusion_reason"])
        new_counts["excluded_new"] = len(excl_new)
        all_new.extend(excl_new)

        write_csv(out_dir / "all_new.csv", all_new, extra_cols=["exclusion_reason"])
        new_counts["all_new"] = len(all_new)

        info = {
            "baselines": used,
            "baseline_parcel_ids": len(seen),
            "new_counts": new_counts,
        }
        (out_dir / "dedupe_manifest.json").write_text(
            json.dumps(info, indent=2), encoding="utf-8"
        )
        return info

    # --- entrypoints -------------------------------------------------------------

    def run(
        self,
        *,
        reuse_join_cache: str = "",
        dedupe: bool = False,
        dedupe_against: Optional[List[Path]] = None,
        refresh_owners: bool = False,
    ) -> dict:
        run_id = datetime.now().strftime("%Y-%m-%d_%H%M%S")
        run_dir = self.cfg.outputs_dir / run_id
        cache_dir = run_dir / "cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        print(f"Run id: {run_id}")
        print(f"Output: {run_dir}")
        print(f"Settings: {self.cfg.settings_path}")
        print(
            f"EB_ALLOW_VACANT={self.cfg.eb_allow_vacant}; "
            f"AV in suffix map={self.cfg.suffix_map.get('AV')}"
        )
        print(f"Included zones: {len(self.cfg.all_included_zones())}")

        if reuse_join_cache:
            return self._run_cached(
                run_dir=run_dir,
                cache_dir=cache_dir,
                prior_id=reuse_join_cache,
                dedupe=dedupe,
                dedupe_against=dedupe_against,
                refresh_owners=refresh_owners,
            )
        return self._run_full(
            run_dir=run_dir,
            cache_dir=cache_dir,
            dedupe=dedupe,
            dedupe_against=dedupe_against,
            refresh_owners=refresh_owners,
        )

    def _run_cached(
        self,
        *,
        run_dir: Path,
        cache_dir: Path,
        prior_id: str,
        dedupe: bool,
        dedupe_against: Optional[List[Path]],
        refresh_owners: bool,
    ) -> dict:
        prior = Path(prior_id)
        if not prior.is_absolute():
            prior = self.cfg.outputs_dir / prior
        join_csv = prior / "cache" / "01_joined_parcels.csv"
        if not join_csv.exists():
            raise SystemExit(f"Missing join cache: {join_csv}")

        print(f"Reusing join cache from {prior}")
        for name in (
            "01_joined_parcels.csv",
            "zoning_qualifying_subdistricts.json",
            "parcels_mixed_use.json",
        ):
            src = prior / "cache" / name
            if src.exists():
                (cache_dir / name).write_bytes(src.read_bytes())

        zone_plain = self.load_zone_map_from_join_cache(join_csv)
        print(f"Loaded {len(zone_plain)} parcel->zone assignments")

        parcels = self.load_parcel_features(cache_dir)
        zone_by_pid = {pid: (zone, None) for pid, zone in zone_plain.items()}
        sales_map = self.load_sales_map_from_prior_scored(prior)
        print(f"Reused {len(sales_map)} prior sale rows (no sales download)")
        return self.run_tiering(
            run_dir=run_dir,
            cache_dir=cache_dir,
            parcels=parcels,
            zone_by_pid=zone_by_pid,
            sales_map=sales_map,
            reuse_note=str(prior),
            do_dedupe=dedupe,
            dedupe_against=dedupe_against,
            owners_prior=prior,
            refresh_owners=refresh_owners,
        )

    def _run_full(
        self,
        *,
        run_dir: Path,
        cache_dir: Path,
        dedupe: bool,
        dedupe_against: Optional[List[Path]],
        refresh_owners: bool,
    ) -> dict:
        parcels = self.load_parcel_features(cache_dir)
        zoning_path = self.download_expanded_zoning(cache_dir)
        zoning = json.loads(zoning_path.read_text(encoding="utf-8"))["features"]
        print(f"Zoning polygons: {len(zoning)}")

        print("Spatial join parcels -> zoning...")
        zones = self.assign_zones(parcels, zoning)

        joined_rows = []
        zone_by_pid: Dict[str, Tuple[Optional[str], Optional[str]]] = {}
        for feat, (zone_sub, zone_dist) in zip(parcels, zones):
            props = feat.get("properties") or {}
            pid = str(props.get("MAP_PAR_ID") or props.get("PID") or "")
            zone_by_pid[pid] = (zone_sub, zone_dist)
            joined_rows.append(
                {
                    "parcel_id": pid,
                    "city": props.get("CITY"),
                    "zoning_subdistrict": zone_sub,
                    "zoning_district": zone_dist,
                    "lu_desc": props.get("LU_DESC"),
                    "land_sf": props.get("LAND_SF"),
                    "owner": props.get("OWNER"),
                }
            )
        write_csv(
            cache_dir / "01_joined_parcels.csv",
            [
                {
                    **{c: "" for c in OUTPUT_COLUMNS},
                    "parcel_id": r["parcel_id"],
                    "neighborhood": r["city"],
                    "verified_zoning_subdistrict": r["zoning_subdistrict"] or "",
                    "owner_name": r["owner"] or "",
                    "lot_size_sf": r["land_sf"] or "",
                    "current_use": r["lu_desc"] or "",
                }
                for r in joined_rows
            ],
        )

        qual_ids = []
        for feat in parcels:
            props = feat.get("properties") or {}
            pid = str(props.get("MAP_PAR_ID") or props.get("PID") or "")
            zone_sub, _ = zone_by_pid.get(pid, (None, None))
            if not zone_sub:
                continue
            lane = self.qualify_lane(
                zone_sub,
                props.get("LU_DESC") or "",
                to_float(props.get("LAND_SF")),
            )
            if lane:
                qual_ids.append(pid)

        print(f"Fetching sales for {len(qual_ids)} parcels...")
        sales_map = self.fetch_sales(qual_ids) if qual_ids else {}

        # Prefer newest prior owners cache on full runs unless refreshing
        owners_prior = None
        if not refresh_owners:
            prior_owners = self.find_prior_cache_file(OWNERS_CACHE_NAME)
            if prior_owners:
                owners_prior = prior_owners.parent.parent

        return self.run_tiering(
            run_dir=run_dir,
            cache_dir=cache_dir,
            parcels=parcels,
            zone_by_pid=zone_by_pid,
            sales_map=sales_map,
            reuse_note="",
            do_dedupe=dedupe,
            dedupe_against=dedupe_against,
            owners_prior=owners_prior,
            refresh_owners=refresh_owners,
        )
