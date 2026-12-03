# Data sources

| Need | Source |
|------|--------|
| Parcel attributes / geometry | Boston Assessing parcel join FY26 + local `data/*.json` cache |
| Zoning | Boston Plans Zoning_Subdistricts FeatureServer |
| Sales | `properties_boston_gov` FeatureServer **11** |
| **Full owner names** | `properties_boston_gov` FeatureServer **7** (`current_owners`) |
| **Address normalize (absentee)** | **libpostal** (US/global models baked into Docker at `/postal-data`) + local cleanup |

## Dev fixture

`data/01_mock_parcels_residential_100.json` is the parcel cache shipped with this tree: 100 residential features. Street addresses and owner names are synthetic; use codes, sizes, values, city, ZIP, and geometry match the source extract. `load_parcel_features` loads every `data/*.json` FeatureCollection and de-duplicates parcel ids. Zoning, sales, and current-owner enrichment still come from the feature services above when you run the pipeline.

## Owner enrichment

Parcel-join `OWNER` is often a **single truncated line**. The website shows multi-line owners.

Pipeline joins `current_owners` rows for each `parcel_id` (latest `fiscal_year` / `quarter`, ordered by `seqno`) into one string before owner-type classification.

Fallback: truncated `OWNER` if layer 7 has no rows.

## Absentee / address matching

`src/address_normalize.py`:

1. Local cleanup (strip trailing `&`, punctuation, collapse whitespace)  
2. **libpostal** `expand_address` / `parse_address` for house number + road (when available)  
3. Street key with spaces removed (`HARBOR VIEW` ≈ `HARBORVIEW`) and aliases (`MT` → `MOUNT`)  
4. Owner-occupied = same house number + same street key (city/ZIP ignored)  
5. Adjacent-lot = same street key within ± house-number delta from `settings.yml`

Docker image sets `LIBPOSTAL_DATA_DIR=/postal-data` and downloads models at **image build**.
