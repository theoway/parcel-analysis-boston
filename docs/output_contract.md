# Output contract

Each run writes:

```
outputs/
  _history/                   # empty in git; optional local seen_parcel_ids.txt
  YYYY-MM-DD_HHMMSS/
    tier_a.csv                  # internal (debug columns)
    tier_b.csv
    tier_c.csv
    excluded.csv
    output_tier_a.csv           # client delivery format (always)
    output_tier_b.csv
    output_tier_c.csv
    new_unique/                 # when --dedupe
      tier_a_new.csv
      tier_b_new.csv
      tier_c_new.csv
      excluded_new.csv
      all_new.csv
      dedupe_manifest.json
    cache/
      settings_used.yml         # exact YAML for this run
      run_manifest.json
      01_joined_parcels.csv
      02_qualified_pool.csv
      03_current_owners_enriched.csv
      04_tier_scored.csv
```

- **No row-count cap** — full pools always.  
- **`output_tier_*.csv`** — client-facing delivery columns (Parcel ID, Property Address, …, Verified portal URL, Multi-property flag, Hold duration). Written every run from the internal tier rows.  
- **`--dedupe`** — parcels whose `parcel_id` was not seen in prior run folders and/or `outputs/_history/seen_parcel_ids.txt`.  
- **Git:** only empty `outputs/` and `outputs/_history/` placeholders are tracked. Run folders and `seen_parcel_ids.txt` are gitignored (local only).  
- Handpick Stage-1 list of 15 from Tier A + B outside the pipeline.
