"""Current-owners enrichment (ArcGIS layer 7) with optional cache reuse."""

from __future__ import annotations

import csv
import json
import urllib.parse
import urllib.request
from collections import defaultdict
from pathlib import Path
from typing import Dict, List, Optional, Tuple

CURRENT_OWNERS_QUERY_URL = (
    "https://gisportal.boston.gov/arcgis/rest/services/Assessing/"
    "properties_boston_gov/FeatureServer/7/query"
)

OWNERS_CACHE_NAME = "03_current_owners_enriched.csv"


class OwnerEnricher:
    """Fetch and cache multi-line owner names from current_owners."""

    def __init__(self, query_url: str = CURRENT_OWNERS_QUERY_URL, chunk_size: int = 50):
        self.query_url = query_url
        self.chunk_size = chunk_size

    @staticmethod
    def load_cache(path: Path) -> Dict[str, str]:
        if not path.exists():
            return {}
        out: Dict[str, str] = {}
        with path.open(encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                pid = (row.get("parcel_id") or "").strip()
                name = (row.get("owner_name") or "").strip()
                if pid and name:
                    out[pid] = name
        return out

    @staticmethod
    def write_cache(path: Path, owners: Dict[str, str], output_columns: List[str]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=output_columns, extrasaction="ignore")
            w.writeheader()
            for pid, name in sorted(owners.items()):
                row = {c: "" for c in output_columns}
                row["parcel_id"] = pid
                row["owner_name"] = name
                w.writerow(row)

    def fetch(self, parcel_ids: List[str]) -> Dict[str, str]:
        """Join multi-row owner_name lines (latest fiscal_year/quarter, seqno order)."""
        if not parcel_ids:
            return {}

        rows_by_pid: Dict[str, List[Tuple[int, int, int, str]]] = defaultdict(list)
        for i in range(0, len(parcel_ids), self.chunk_size):
            chunk = parcel_ids[i : i + self.chunk_size]
            id_list = ", ".join(f"'{pid}'" for pid in chunk)
            where = f"parcel_id IN ({id_list})"
            params = {
                "where": where,
                "outFields": "parcel_id,fiscal_year,quarter,seqno,owner_name",
                "returnGeometry": "false",
                "f": "json",
            }
            url = self.query_url + "?" + urllib.parse.urlencode(params)
            try:
                with urllib.request.urlopen(url, timeout=90) as resp:
                    data = json.loads(resp.read().decode())
            except Exception as exc:
                print(f"  current_owners fetch warning: {exc}")
                continue
            for feat in data.get("features", []):
                attrs = feat.get("attributes") or {}
                pid = str(attrs.get("parcel_id") or "")
                name = (attrs.get("owner_name") or "").strip()
                if not pid or not name:
                    continue
                fy = int(attrs.get("fiscal_year") or 0)
                q = int(attrs.get("quarter") or 0)
                seq = int(attrs.get("seqno") or 0)
                rows_by_pid[pid].append((fy, q, seq, name))
            if (i // self.chunk_size) % 20 == 0:
                print(
                    f"  current_owners progress "
                    f"{min(i + self.chunk_size, len(parcel_ids))}/{len(parcel_ids)}"
                )

        owners: Dict[str, str] = {}
        for pid, rows in rows_by_pid.items():
            latest_fy_q = max((fy, q) for fy, q, _seq, _name in rows)
            names = [
                name
                for fy, q, seq, name in sorted(rows, key=lambda r: (r[0], r[1], r[2]))
                if (fy, q) == latest_fy_q
            ]
            joined: List[str] = []
            for name in names:
                if not joined or joined[-1] != name:
                    joined.append(name)
            owners[pid] = " ".join(joined)
        return owners

    def resolve(
        self,
        parcel_ids: List[str],
        *,
        cache_path: Path,
        prior_cache: Optional[Path] = None,
        refresh: bool = False,
        output_columns: Optional[List[str]] = None,
    ) -> Dict[str, str]:
        """Reuse prior/current cache when possible; fetch only missing IDs."""
        owners: Dict[str, str] = {}
        if not refresh:
            if prior_cache and prior_cache.exists():
                owners.update(self.load_cache(prior_cache))
                print(f"Reused {len(owners)} owners from {prior_cache}")
            elif cache_path.exists():
                owners.update(self.load_cache(cache_path))
                print(f"Reused {len(owners)} owners from {cache_path}")

        missing = [pid for pid in parcel_ids if pid not in owners]
        if missing:
            print(f"Fetching current_owners for {len(missing)} parcels "
                  f"({len(owners)} cached)...")
            fetched = self.fetch(missing)
            owners.update(fetched)
        else:
            print(f"Owners fully cached ({len(owners)}); skipped ArcGIS fetch")

        if output_columns:
            self.write_cache(cache_path, owners, output_columns)
        return owners

    @staticmethod
    def resolve_name(props: dict, owners_map: Dict[str, str], pid: str) -> str:
        enriched = (owners_map.get(pid) or "").strip()
        if enriched:
            return enriched
        return (props.get("OWNER") or props.get("OWNER1") or "").strip()
