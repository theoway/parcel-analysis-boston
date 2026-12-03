# Config guide (non-technical)

## Single source of truth

**Edit [`config/settings.yml`](../config/settings.yml) before every run.**  
This file controls thresholds, toggles, target cities, **which zoning codes / land uses qualify**, and all runtime **lookups** (owner keywords, address suffixes, use labels, LU exclusions).

Do **not** edit Python for those changes. Do **not** use files under `config/legacy/` at runtime (archived reference only).

## How inclusions work

Each lane under `qualification.lanes` lists:

- `zones` — zoning subdistrict codes that may qualify for that lane  
- `lu_desc` — assessor use descriptions allowed for that lane  

**To stop scoring a zone:** delete it from the list (or comment with `#`).  
**To add a zone back:** add the exact code under the right lane’s `zones`.

### Current Jack cut (Aug 2026)

- **Keep R1** — lane `R1` includes zone `R1` only  
- **No `1F-*`** — do not list `1F-5000`, `1F-6000`, etc.  
- **No `2F-5000`** — omitted from `R2` (and `LARGE_LOT`) zone lists  
- Other 2F codes (`2F`, `2F-3000`, `2F-4000`, `2F-6000`, `2F-7000`) remain  

Use **exact codes** (avoid wildcards like `2F-*`) so you do not accidentally re-include `2F-5000`.

## Thresholds & toggles

Under `thresholds:` and `toggles:` in the same YAML (lot sizes, hold years, `eb_allow_vacant`, etc.).

## Lookups (in settings.yml)

| YAML key | Purpose |
|----------|---------|
| `lookups.owner_keywords` | Institutional / Trust / Investor keyword matching |
| `lookups.address_suffixes` | Address normalization (AV→AVE, etc.) |
| `lookups.current_use_labels` | Deliverable use labels |
| `lookups.global_lu_exclusions` | Hard LU never-qualify list |

## After editing

```bash
# Fast: reuse joins + sales + owners from a prior run
docker compose run --rm app \
  python src/run_scoring.py --reuse-join-cache 2026-08-09_1417 --dedupe
```

Each run copies your YAML to `outputs/<run_id>/cache/settings_used.yml` for audit.
