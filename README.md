# Boston parcel analysis

Deterministic, config-driven screening of Boston residential parcels into **Tier A / B / C** plus **excluded**, with step-level `tier_reasons`.

**Single source of truth:** [`config/settings.yml`](config/settings.yml) — thresholds, toggles, zone/LU allowlists, owner keywords, address suffixes, use labels, and LU exclusions. Edit YAML, not Python (and not the archived CSVs under `config/legacy/`).

Licensed under the MIT License. See [`LICENSE`](LICENSE).

## Dev data

This tree includes one parcel fixture for local development:

`data/01_mock_parcels_residential_100.json`

| | |
|--|--|
| Records | 100 residential parcels (FeatureCollection) |
| Cities | Dorchester, Roxbury, Mattapan, Roslindale, Hyde Park, East Boston |
| Synthetic fields | `FULL_ADDRESS`, `ST_NAME`, `MAIL_STREET_ADDRESS`, `OWNER`, `MAIL_ADDRESSEE` |
| Unchanged fields | Use code, lot and building size, values, year built, city, ZIP, mail city/state/ZIP, geometry, parcel id |

Street names are replaced with a stable fake name, so a site address and a mailing address that were on the same street still share a street after anonymization, and house numbers are unchanged. Owner strings are replaced with a stable fake of the same owner class (individual, trust, investor, or institutional). The same source owner always maps to the same fake name, so multi-property grouping still works.

`ScoringPipeline.load_parcel_features` reads **every** `data/*.json` FeatureCollection and de-duplicates on parcel id. The mock file is enough for a dev run. To score a larger extract, add another GeoJSON file under `data/` (those bulk files are gitignored; the mock is not).

A scoring run still downloads zoning polygons, mixed-use parcels, sales, and current-owner rows from the Boston feature services. Those calls need network access. Owner names returned by the current-owners layer are live assessor names; the mock only replaces names stored on the parcel fixture.

## Quick start (Docker)

```bash
# From this repo root. The first build compiles libpostal and downloads address models (slow, large).
docker compose build

docker compose run --rm app python src/run_scoring.py --dedupe
```

Requires Docker Desktop with enough memory for the first build. The image sets `LIBPOSTAL_DATA_DIR=/postal-data`. Compose mounts `./data` and `./outputs`, so the mock fixture and run folders are visible in the container.

### Local (without Docker)

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt   # postal may fail without system libpostal; the pipeline still runs
export PYTHONPATH=src
python src/run_scoring.py --dedupe
```

`pip install` of `postal` needs libpostal. Address checks fall back to the local normalizer when that library is missing. Docker is the path that includes libpostal.

## Testing

Tests live in `tests/` and use the standard-library `unittest` runner. They load `config/settings.yml` and exercise qualification, tier rules, address checks, owner enrichment, dedupe, and both CLIs. HTTP calls to the Boston feature services are stubbed, so the suite does not need a network connection or Docker.

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt   # postal may fail without system libpostal
export PYTHONPATH=src
python -m unittest discover -s tests -v
```

Address checks use the local normalizer when libpostal is not installed — the same fallback a local scoring run uses.

What the suite covers:

- Lane qualification from `settings.yml` (inclusions, the 3F-D-2000 lot minimum, the East Boston vacant toggle, large-lot and mixed-use lanes)
- Tier order: start at B, promote, trust bump, hold bump, A-gate, then demotions
- Absentee and adjacent-lot address matching
- Owner-type keywords, and current-owner cache / fetch parsing
- CSV outputs, client delivery columns, and `--dedupe`
- `run_scoring.py` and `compare_runs.py` argument handling
- An offline pass over `data/01_mock_parcels_residential_100.json`, with zoning and owner names supplied in the test so ArcGIS is not called

A failing test names the rule it expected (`QUAL`, `PROMOTE_A`, `A_GATE`, `DEMOTE_C`, and so on). Change `config/settings.yml` when the policy changed. Change the assertion when the code is wrong.

## How to run

Each run writes `outputs/<run_id>/`. The run id is the local timestamp `YYYY-MM-DD_HHMMSS`. Use that folder name in later commands.

| Scenario | Command | What it does |
|----------|---------|--------------|
| **Full run** | `python src/run_scoring.py --dedupe` | Load `data/*.json`, spatial-join zoning, download sales. Reuses a prior `current_owners` cache when one exists. Writes a new `outputs/<run_id>/`. |
| **Cached rescore** (rules / absentee / YAML changes) | `python src/run_scoring.py --reuse-join-cache <run_id> --dedupe` | Reuses join + sales + owners from `<run_id>`. Use after editing `settings.yml`. |
| **Force fresh owners** | `python src/run_scoring.py --reuse-join-cache <run_id> --refresh-owners --dedupe` | Same as cached, but re-downloads ArcGIS `current_owners`. |
| **Full + refresh owners** | `python src/run_scoring.py --refresh-owners --dedupe` | Full path and re-fetch owner names. |
| **Compare two runs** | `python src/compare_runs.py --old <run_id_a> --new <run_id_b>` | Tier counts and an optional parcel spotlight. |

```bash
export PYTHONPATH=src

# First run against the mock fixture (and any other data/*.json)
python src/run_scoring.py --dedupe

# After editing settings.yml — reuse the run folder just written
python src/run_scoring.py --reuse-join-cache <run_id> --dedupe

# Diff tiers
python src/compare_runs.py --old <run_id_a> --new <run_id_b> --parcels <parcel_id>
```

### CLI flags

| Flag | Meaning |
|------|---------|
| `--reuse-join-cache <run_id>` | Reuse `01_joined_parcels`, sales (from scored CSV), and `03_current_owners_enriched` |
| `--refresh-owners` | Ignore the owners cache; re-query ArcGIS layer 7 |
| `--dedupe` | Write `new_unique/` versus prior runs and `outputs/_history` |
| `--dedupe-against a,b` | Limit dedupe baselines to those run folders |
| `--settings path` | Alternate `settings.yml` |
| `--format-output-tiers <run_id>` | Rebuild `output_tier_*.csv` from existing `tier_*.csv` |

## Output folder structure

`outputs/` ships empty (folder markers only). Run folders are created locally and are gitignored.

```
outputs/
  .gitkeep
  _history/
    .gitkeep
    seen_parcel_ids.txt             # optional; gitignored
  YYYY-MM-DD_HHMMSS/
    tier_a.csv                      # internal (full debug columns)
    tier_b.csv
    tier_c.csv
    excluded.csv
    output_tier_a.csv               # client delivery format
    output_tier_b.csv
    output_tier_c.csv
    new_unique/                     # only when --dedupe
      tier_a_new.csv
      tier_b_new.csv
      tier_c_new.csv
      excluded_new.csv
      all_new.csv
      dedupe_manifest.json
    cache/
      settings_used.yml
      run_manifest.json
      01_joined_parcels.csv
      02_qualified_pool.csv
      03_current_owners_enriched.csv
      04_tier_scored.csv
```

| Path | Purpose |
|------|---------|
| `outputs/<run_id>/` | Full results for one run (tiers + cache). Local only. |
| `tier_*.csv`, `excluded.csv` | Internal tables (`tier_reasons`, owner type, flags). |
| `output_tier_*.csv` | Client delivery CSVs (parcel id, address, zoning, sale, owner, portal link, multi-property, hold duration). Written every run. |
| `cache/` | Joins, owner enrich, scored pool, settings snapshot. |
| `new_unique/` | Parcels not seen in prior run folders and/or `_history` (`--dedupe`). |
| `outputs/_history/` | Optional cumulative id list for dedupe. One parcel id per line in `seen_parcel_ids.txt`. |

More detail: [`docs/output_contract.md`](docs/output_contract.md).

## Change rules without coding

Edit [`config/settings.yml`](config/settings.yml):

- `thresholds` / `toggles` / `targets`
- `qualification.lanes` — zone + LU inclusions
- `lookups.owner_keywords` — Institutional / Trust / Investor matching
- `lookups.address_suffixes` — AV to AVE, STREET to ST, and the rest
- `lookups.current_use_labels` — deliverable use labels
- `lookups.global_lu_exclusions` — hard never-qualify LUs

Guide: [`docs/config_guide.md`](docs/config_guide.md)

## Docs

- [Config guide](docs/config_guide.md)
- [Qualification](docs/qualification_rules.md)
- [Tier pipeline](docs/tier_pipeline.md)
- [Data sources](docs/data_sources.md) (includes the dev fixture and current_owners layer 7)
- [Output contract](docs/output_contract.md)

## Layout

```
LICENSE                  # MIT
config/settings.yml      # policy + lookups
config/legacy/           # archived CSVs (not loaded at runtime)
src/run_scoring.py       # CLI
src/scoring_pipeline.py  # ScoringPipeline
src/pipeline_config.py   # PipelineConfig
src/owners.py            # OwnerEnricher
src/address_normalize.py
src/compare_runs.py
data/01_mock_parcels_residential_100.json
tests/                   # unittest suite; no network
outputs/                 # empty until a run
docs/
```
