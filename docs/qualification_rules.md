# Qualification rules

Runtime policy lives in **`config/settings.yml`** (`qualification.lanes` inclusions). Docs follow YAML.

## Locked interpretation (Jack Aug 2026)

- Keep **R1** lane with zone **R1** only  
- Omit all **`1F-*`** zones from every allowlist  
- Omit **`2F-5000`** from every allowlist  

## Lanes (summary)

| Lane | Zones (inclusions) | Notes |
|------|--------------------|--------|
| R1 | R1 | No 1F-* |
| R2 | R2, 2F, 2F-3000, 2F-4000, 2F-6000, 2F-7000 | No 2F-5000 |
| MFR | MFR, MFR/LS, folded 3F-* | See YAML |
| 3F-D-2000 | 3F-D-2000 / 3F-D_2000 | Min lot from thresholds |
| EB3_EB4 | EBR-3, EBR-4 | Vacant LU if `eb_allow_vacant` |
| LARGE_LOT | R2/MFR/3F family zones in YAML | LAND_SF > large_lot_sf |
| MIXED_USE | Zone must be on a structural lane | Forced Tier C later |

See [config_guide.md](config_guide.md) to edit inclusions before a run.
