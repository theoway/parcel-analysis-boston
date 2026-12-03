# Tier pipeline

Authoritative order (locked):

1. **START** — qualified parcels start at B  
2. **PROMOTE_A** — size/ratio/MFR-6k + clean absentee + Individual/Trust-Estate  
3. **TRUST_BUMP** — Trust-Estate +1  
4. **HOLD_BUMP** — hold ≥ threshold years +1  
5. **A-GATE** — if tier A and not clean absentee → cap at B  
6. **DEMOTE_C** — demote flags win (SMALL_LOT, ADJACENT_LOT, RECENT_INVESTOR, MIXED_USE, NON_MARKET_NO_SIGNAL)

![Tier Pipeline v2 — A-Gate](tier_pipeline_v2_a_gate.png)

```mermaid
flowchart TD
    A[Load inputs] --> B[Spatial join Parcel to Zoning]
    B --> C{Lane qualification YAML inclusions}
    C -->|No match| X[excluded failed_qualification]
    C -->|Qualified| D[Owner type classification]
    D -->|Institutional| E[excluded institutional_owner]
    D -->|Other| F[Absentee sales hold multi-property]
    F --> G[START B]
    G --> H{PROMOTE_A}
    H -->|Pass| I[Tier A]
    H -->|Fail| J[Keep B]
    I --> K[TRUST_BUMP]
    J --> K
    K --> L[HOLD_BUMP]
    L --> AG{A-GATE not clean absentee?}
    AG -->|Yes| AGFIX[Cap B]
    AG -->|No| M
    AGFIX --> M
    M{DEMOTE_C}
    M -->|Any| N[Tier C]
    M -->|None| O[Stay A or B]
    N --> P[Write outputs]
    O --> P
```

Thresholds and toggles: `config/settings.yml`.
