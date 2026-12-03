"""Shared fixtures for the scoring test suite.

Tests import this module first so ``src`` is importable when the suite is
launched with ``python -m unittest discover -s tests``.
"""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from pipeline_config import PipelineConfig  # noqa: E402
from scoring_pipeline import ScoringPipeline  # noqa: E402

SETTINGS_PATH = ROOT / "config" / "settings.yml"
MOCK_PARCELS = ROOT / "data" / "01_mock_parcels_residential_100.json"

# Fixed clock so investor-month and hold checks do not depend on today.
NOW = datetime(2026, 6, 15, tzinfo=timezone.utc)


def load_config(path: Optional[Path] = None) -> PipelineConfig:
    return PipelineConfig.load(path or SETTINGS_PATH)


def load_pipeline(path: Optional[Path] = None) -> ScoringPipeline:
    return ScoringPipeline(load_config(path))


def square(x: float, y: float, size: float = 0.01) -> dict:
    """Closed axis-aligned ring. ``size`` is in degrees."""
    return {
        "type": "Polygon",
        "coordinates": [
            [
                [x, y],
                [x + size, y],
                [x + size, y + size],
                [x, y + size],
                [x, y],
            ]
        ],
    }


def feature(
    pid: str,
    geometry: Optional[dict] = None,
    **props: Any,
) -> dict:
    """One parcel feature with the assessor fields the pipeline reads."""
    base: Dict[str, Any] = {
        "MAP_PAR_ID": pid,
        "PID": pid,
        "CITY": "DORCHESTER",
        "LU_DESC": "SINGLE FAM DWELLING",
        "LAND_SF": 9000,
        "GROSS_AREA": 2000,
        "TOTAL_VALUE": 500000,
        "FULL_ADDRESS": "10 OAK ST, DORCHESTER, MA 02124",
        "ST_NAME": "OAK ST",
        "MAIL_STREET_ADDRESS": "99 PINE AVE",
        "MAIL_CITY": "QUINCY",
        "MAIL_STATE": "MA",
        "MAIL_ZIP_CODE": "02169",
        "OWNER": "JANE DOE",
        "YR_BUILT": 1920,
    }
    base.update(props)
    return {
        "type": "Feature",
        "geometry": geometry if geometry is not None else square(0, 0),
        "properties": base,
    }


def zoning_feature(
    subdistrict: str,
    district: str = "Dorchester Neighborhood",
    geometry: Optional[dict] = None,
) -> dict:
    return {
        "type": "Feature",
        "geometry": geometry if geometry is not None else square(-0.05, -0.05, 0.2),
        "properties": {
            "Zoning_Subdistrict": subdistrict,
            "Zoning_District": district,
        },
    }


def reason_has(reasons: str, token: str) -> bool:
    return token in (reasons or "")
