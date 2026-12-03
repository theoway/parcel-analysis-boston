"""Back-compat shim — prefer pipeline_config.PipelineConfig."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from pipeline_config import (
    DEFAULT_SETTINGS_PATH,
    REPO_ROOT,
    PipelineConfig,
    load_settings,
    load_yaml,
)

__all__ = [
    "REPO_ROOT",
    "DEFAULT_SETTINGS_PATH",
    "PipelineConfig",
    "load_settings",
    "load_yaml",
    "thresholds_from_settings",
    "target_cities",
    "vacant_lu",
    "mixed_use_lu",
    "lane_config",
    "all_included_zones",
    "structural_lane_ids",
    "resolve_paths",
    "load_owner_keywords",
    "load_suffix_map",
    "load_current_use_map",
    "load_global_exclusions",
]


def thresholds_from_settings(settings: dict) -> Dict[str, Any]:
    return PipelineConfig.load(Path(settings["_settings_path"])).thresholds


def target_cities(settings: dict) -> tuple:
    return tuple((settings.get("targets") or {}).get("cities") or [])


def vacant_lu(settings: dict) -> frozenset:
    q = settings.get("qualification") or {}
    return frozenset(q.get("vacant_lu") or [])


def mixed_use_lu(settings: dict) -> frozenset:
    q = settings.get("qualification") or {}
    return frozenset(q.get("mixed_use_lu") or [])


def lane_config(settings: dict) -> Dict[str, dict]:
    q = settings.get("qualification") or {}
    lanes = q.get("lanes") or {}
    return {str(k): (v or {}) for k, v in lanes.items()}


def all_included_zones(settings: dict) -> Set[str]:
    return PipelineConfig.load(Path(settings["_settings_path"])).all_included_zones()


def structural_lane_ids(settings: dict) -> List[str]:
    return PipelineConfig.load(Path(settings["_settings_path"])).structural_lane_ids()


def resolve_paths(settings: dict) -> Dict[str, Path]:
    cfg = PipelineConfig.load(Path(settings.get("_settings_path") or DEFAULT_SETTINGS_PATH))
    return {
        "repo_root": REPO_ROOT,
        "data_dir": cfg.data_dir,
        "outputs_dir": cfg.outputs_dir,
        "config_dir": cfg.config_dir,
        "settings_path": cfg.settings_path,
    }


def load_owner_keywords(config_dir: Path) -> List[tuple]:
    """Deprecated: keywords now live in settings.yml lookups."""
    return PipelineConfig.load().owner_keywords


def load_suffix_map(config_dir: Path) -> Dict[str, str]:
    return PipelineConfig.load().suffix_map


def load_current_use_map(config_dir: Path) -> Dict[str, str]:
    return PipelineConfig.load().current_use_labels


def load_global_exclusions(config_dir: Path) -> frozenset:
    return PipelineConfig.load().global_exclude_lu
