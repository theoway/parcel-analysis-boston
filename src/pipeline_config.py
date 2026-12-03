"""Pipeline configuration — single source of truth from config/settings.yml."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SETTINGS_PATH = REPO_ROOT / "config" / "settings.yml"

OwnerKeyword = Tuple[str, str, str]  # (owner_type, keyword_upper, match_type)


@dataclass
class PipelineConfig:
    """Loaded settings.yml: thresholds, qualification, and lookup tables."""

    raw: dict
    settings_path: Path
    thresholds: Dict[str, Any]
    cities: Tuple[str, ...]
    vacant_lu: frozenset
    mixed_use_lu: frozenset
    global_exclude_lu: frozenset
    lanes: Dict[str, dict]
    owner_keywords: List[OwnerKeyword]
    suffix_map: Dict[str, str]
    current_use_labels: Dict[str, str]
    data_dir: Path
    outputs_dir: Path
    config_dir: Path

    @classmethod
    def load(cls, path: Optional[Path] = None) -> "PipelineConfig":
        settings_path = path or DEFAULT_SETTINGS_PATH
        with settings_path.open(encoding="utf-8") as f:
            raw = yaml.safe_load(f) or {}
        if not isinstance(raw, dict):
            raise ValueError(f"settings must be a mapping: {settings_path}")
        raw["_settings_path"] = str(settings_path)

        thr = dict(raw.get("thresholds") or {})
        toggles = raw.get("toggles") or {}
        if "eb_allow_vacant" in toggles:
            thr["eb_allow_vacant"] = bool(toggles["eb_allow_vacant"])

        q = raw.get("qualification") or {}
        lanes = {str(k): (v or {}) for k, v in (q.get("lanes") or {}).items()}

        paths = raw.get("paths") or {}
        data_dir = REPO_ROOT / (paths.get("data_dir") or "data")
        outputs_dir = REPO_ROOT / (paths.get("outputs_dir") or "outputs")
        config_dir = REPO_ROOT / (paths.get("config_dir") or "config")

        lookups = raw.get("lookups") or {}
        return cls(
            raw=raw,
            settings_path=settings_path,
            thresholds=thr,
            cities=tuple((raw.get("targets") or {}).get("cities") or []),
            vacant_lu=frozenset(q.get("vacant_lu") or []),
            mixed_use_lu=frozenset(q.get("mixed_use_lu") or []),
            global_exclude_lu=frozenset(lookups.get("global_lu_exclusions") or []),
            lanes=lanes,
            owner_keywords=_parse_owner_keywords(lookups.get("owner_keywords") or []),
            suffix_map=_parse_suffix_map(lookups.get("address_suffixes") or []),
            current_use_labels={
                str(k): str(v)
                for k, v in (lookups.get("current_use_labels") or {}).items()
            },
            data_dir=data_dir,
            outputs_dir=outputs_dir,
            config_dir=config_dir,
        )

    def structural_lane_ids(self) -> List[str]:
        order = ["R1", "R2", "MFR", "3F-D-2000", "EB3_EB4"]
        return [lid for lid in order if lid in self.lanes]

    def all_included_zones(self) -> Set[str]:
        zones: Set[str] = set()
        for lane_id, cfg in self.lanes.items():
            if lane_id == "MIXED_USE":
                continue
            for z in cfg.get("zones") or []:
                zones.add(str(z))
        return zones

    @property
    def eb_allow_vacant(self) -> bool:
        return bool(self.thresholds.get("eb_allow_vacant", False))


def _parse_owner_keywords(rows: List[dict]) -> List[OwnerKeyword]:
    out: List[OwnerKeyword] = []
    for r in rows:
        otype = str(r.get("owner_type") or "").strip()
        kw = str(r.get("keyword") or "").strip().upper()
        match = str(r.get("match_type") or "contains").strip().lower()
        if otype and kw:
            out.append((otype, kw, match))
    return out


def _parse_suffix_map(rows: List[dict]) -> Dict[str, str]:
    mapping: Dict[str, str] = {}
    for row in rows:
        token = str(row.get("canonical") or "").strip().upper()
        if not token:
            continue
        mapping[token] = token
        for alias in row.get("aliases") or []:
            a = str(alias).strip().upper()
            if a:
                mapping[a] = token
    return mapping


# Back-compat helpers used by older import sites / docs snippets
def load_settings(path: Optional[Path] = None) -> dict:
    cfg = PipelineConfig.load(path)
    return cfg.raw


def load_yaml(path: Path) -> dict:
    with path.open(encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    if not isinstance(data, dict):
        raise ValueError(f"settings must be a mapping: {path}")
    return data
