#!/usr/bin/env python3
"""CLI for Boston parcel scoring. See README for run scenarios."""

from __future__ import annotations

import argparse
from pathlib import Path

from pipeline_config import PipelineConfig
from scoring_pipeline import ScoringPipeline, format_output_tiers_from_run


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Boston parcel scoring (config/settings.yml is the single source of truth)"
    )
    parser.add_argument(
        "--reuse-join-cache",
        type=str,
        default="",
        help="Prior run id/path: reuse joins + sales + owners cache (skip spatial join/sales download)",
    )
    parser.add_argument(
        "--refresh-owners",
        action="store_true",
        help="Force re-download current_owners even when a cache exists",
    )
    parser.add_argument(
        "--dedupe",
        action="store_true",
        help="Also write new_unique/ vs prior runs + outputs/_history",
    )
    parser.add_argument(
        "--dedupe-against",
        type=str,
        default="",
        help="Comma-separated run folders or paths to compare against (optional)",
    )
    parser.add_argument(
        "--settings",
        type=str,
        default="",
        help="Optional path to settings.yml (default: config/settings.yml)",
    )
    parser.add_argument(
        "--format-output-tiers",
        type=str,
        default="",
        help="Only rebuild output_tier_*.csv from an existing run folder (no rescore)",
    )
    args = parser.parse_args()

    if args.format_output_tiers:
        cfg = PipelineConfig.load(Path(args.settings) if args.settings else None)
        run_dir = Path(args.format_output_tiers)
        if not run_dir.is_absolute():
            run_dir = cfg.outputs_dir / run_dir
        counts = format_output_tiers_from_run(run_dir)
        print(f"Wrote output_tier_*.csv under {run_dir}: {counts}")
        return

    settings_path = Path(args.settings) if args.settings else None
    cfg = PipelineConfig.load(settings_path)
    pipe = ScoringPipeline(cfg)

    dedupe_against = None
    if args.dedupe_against:
        dedupe_against = []
        for part in args.dedupe_against.split(","):
            part = part.strip()
            if not part:
                continue
            p = Path(part)
            if not p.is_absolute():
                p = cfg.outputs_dir / part
            dedupe_against.append(p)

    pipe.run(
        reuse_join_cache=args.reuse_join_cache,
        dedupe=args.dedupe,
        dedupe_against=dedupe_against,
        refresh_owners=args.refresh_owners,
    )


if __name__ == "__main__":
    main()
