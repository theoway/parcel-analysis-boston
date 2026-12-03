#!/usr/bin/env python3
"""Compare two scoring runs (tier counts + selected parcel ABS notes)."""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from typing import Dict, List, Optional


def load_manifest(run: Path) -> dict:
    p = run / "cache" / "run_manifest.json"
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    return {}


def index_rows(run: Path) -> Dict[str, dict]:
    out: Dict[str, dict] = {}
    for name in ("tier_a.csv", "tier_b.csv", "tier_c.csv", "excluded.csv"):
        path = run / name
        if not path.exists():
            continue
        with path.open(encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                pid = (row.get("parcel_id") or "").strip()
                if pid:
                    row["_file"] = name
                    out[pid] = row
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--old", required=True, help="Prior run folder")
    ap.add_argument("--new", required=True, help="New run folder")
    ap.add_argument(
        "--parcels",
        default="0703100000,1303005000,1303000000",
        help="Comma-separated parcel ids to spotlight",
    )
    ap.add_argument("--out", default="", help="Optional JSON output path")
    args = ap.parse_args()

    old = Path(args.old)
    new = Path(args.new)
    if not old.is_absolute():
        old = Path(__file__).resolve().parent.parent / "outputs" / old
    if not new.is_absolute():
        new = Path(__file__).resolve().parent.parent / "outputs" / new

    old_m = load_manifest(old)
    new_m = load_manifest(new)
    old_idx = index_rows(old)
    new_idx = index_rows(new)

    spotlight = []
    for pid in [p.strip() for p in args.parcels.split(",") if p.strip()]:
        o = old_idx.get(pid)
        n = new_idx.get(pid)
        spotlight.append(
            {
                "parcel_id": pid,
                "old": None
                if not o
                else {
                    "file": o.get("_file"),
                    "tier": o.get("tier"),
                    "owner_mailing_different": o.get("owner_mailing_different"),
                    "tier_reasons": o.get("tier_reasons"),
                },
                "new": None
                if not n
                else {
                    "file": n.get("_file"),
                    "tier": n.get("tier"),
                    "owner_mailing_different": n.get("owner_mailing_different"),
                    "tier_reasons": n.get("tier_reasons"),
                },
            }
        )

    report = {
        "old_run": str(old),
        "new_run": str(new),
        "old_counts": old_m.get("counts"),
        "new_counts": new_m.get("counts"),
        "spotlight_parcels": spotlight,
    }
    out_path = Path(args.out) if args.out else new / "cache" / "absentee_compare.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    print(f"Wrote {out_path}")


if __name__ == "__main__":
    main()
