"""Address normalization for absentee checks (libpostal + local cleanup)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

_POSTAL_OK = False
try:
    from postal.parser import parse_address as _postal_parse
    from postal.expand import expand_address as _postal_expand

    _POSTAL_OK = True
except Exception:  # pragma: no cover - missing lib in non-Docker env
    _postal_parse = None
    _postal_expand = None

# Common street-name aliases assessor data uses (beyond ST/AVE suffixes)
STREET_ALIASES = {
    "MT": "MOUNT",
    "MT.": "MOUNT",
    "BL": "BLVD",  # GALLIVAN BL vs BLVD
    "PK": "PARK",  # ELM HILL PK vs PARK
    "N": "NORTH",
    "S": "SOUTH",
    "E": "EAST",
    "W": "WEST",
    "NW": "NORTHWEST",
    "NE": "NORTHEAST",
    "SW": "SOUTHWEST",
    "SE": "SOUTHEAST",
}

# Trailing street-type tokens stripped when building compare keys —
# only if at least one name token remains (so "PARKWAY ST" keeps PARKWAY).
SUFFIX_TOKENS = frozenset(
    {
        "ST",
        "STREET",
        "AVE",
        "AVENUE",
        "AV",
        "BLVD",
        "BOULEVARD",
        "BL",
        "RD",
        "ROAD",
        "DR",
        "DRIVE",
        "LN",
        "LANE",
        "CT",
        "COURT",
        "PL",
        "PLACE",
        "TER",
        "TERRACE",
        "TE",
        "CIR",
        "CIRCLE",
        "PKWY",
        "PARKWAY",
        # Note: do NOT put PK/PARK here — they alias to each other via
        # suffix_map / STREET_ALIASES; stripping would also collapse PKWY→same stem.
        "HWY",
        "HIGHWAY",
        "HW",
    }
)

UNIT_TOKENS = frozenset(
    {"APT", "UNIT", "STE", "SUITE", "FL", "FLOOR", "REAR", "RM", "ROOM"}
)

# Leading house / range: 6-8 | 6 8 | 10- 12 | 47-49 | 37 | 37R | 37 37R
_HOUSE_PREFIX_RE = re.compile(
    r"""
    ^\s*
    (?P<head>
        \d+[A-Z]?                    # first number (optional letter unit)
        (?:
            \s*-\s*\d+[A-Z]?         # hyphen range
          | (?:\s+\d+[A-Z]?)+        # spaced multi numbers / rear
        )?
    )
    \s+
    """,
    re.VERBOSE | re.IGNORECASE,
)


@dataclass
class AddressParts:
    raw: str
    cleaned: str
    house_number: Optional[int]
    road: str
    street_key: str
    used_postal: bool


def postal_available() -> bool:
    return _POSTAL_OK


def clean_raw(value: Any) -> str:
    if value is None:
        return ""
    text = str(value).upper().strip()
    # Drop trailing junk assessors append (e.g. "ST &")
    text = re.sub(r"[&]+$", "", text)
    text = re.sub(r"\s+[&]\s*$", "", text)
    text = text.replace("&", " ")
    text = re.sub(r"[#].*$", " ", text)
    # Normalize hyphen spacing in ranges: "10- 12" / "10 -12" -> "10-12"
    text = re.sub(r"(\d)\s*-\s*(\d)", r"\1-\2", text)
    # Keep commas (help split street vs city); collapse other punctuation
    text = re.sub(r"[.]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def apply_suffix_map(text: str, suffix_map: Dict[str, str]) -> str:
    tokens = text.split()
    out: List[str] = []
    for t in tokens:
        clean = t.strip(",.")
        if clean in STREET_ALIASES:
            clean = STREET_ALIASES[clean]
        out.append(suffix_map.get(clean, clean))
    return " ".join(out)


_CITY_NAMES = (
    r"DORCHESTER|ROXBURY|MATTAPAN|ROSLINDALE|HYDE PARK|HYDE PK|EAST BOSTON|BOSTON"
)


def primary_house_number(text: str) -> Optional[int]:
    """Leading house id only (6-8, 6 8, 37R) — never ZIP or mid/trailing city digits.

    Assessor rows like \" Dacia ST, DORCHESTER, MA 02125\" have no site number;
    searching the whole string used to treat 02125 as house 2125.
    """
    if not text:
        return None
    # Street line only (before first comma)
    street = text.split(",")[0]
    # Drop trailing MA ZIP / city when commas were missing
    street = re.sub(r"\bMA\s+\d{5}(?:-\d{4})?\s*$", "", street, flags=re.I)
    street = re.sub(
        rf"\b(?:{_CITY_NAMES})(?:\s+MA)?(?:\s+\d{{5}}(?:-\d{{4}})?)?\s*$",
        "",
        street,
        flags=re.I,
    )
    street = street.strip()
    # Leading house only (optional leading hyphen from assessor junk: -325 …)
    m = re.match(r"^-?\s*(\d+)", street)
    if not m:
        return None
    return int(m.group(1))


def street_key(road: str, suffix_map: Optional[Dict[str, str]] = None) -> str:
    """Collapse street into alphanumeric key (HARBOR VIEW == HARBORVIEW)."""
    text = apply_suffix_map(road.upper(), suffix_map or {})
    tokens = [t for t in text.split() if t and t not in UNIT_TOKENS]
    # Strip trailing street-type only while a name token would remain
    while len(tokens) >= 2 and tokens[-1] in SUFFIX_TOKENS:
        tokens.pop()
    text = " ".join(tokens)
    text = re.sub(r"[^A-Z0-9]", "", text)
    return text


def _strip_city_zip(norm: str) -> str:
    """Remove trailing city / MA / ZIP before street-suffix aliasing."""
    norm = re.sub(
        rf",\s*(?:{_CITY_NAMES})\s*,?\s*(MA)?\s*\d*.*$",
        "",
        norm,
        flags=re.I,
    )
    norm = re.sub(r"\bMA\s*\d{0,5}\s*$", "", norm, flags=re.I)
    norm = re.sub(
        rf"\b(?:{_CITY_NAMES})\s*$",
        "",
        norm,
        flags=re.I,
    )
    return norm.strip()


def _road_fallback(text: str, suffix_map: Dict[str, str]) -> str:
    # Strip city/ZIP first so "HYDE PARK" is not aliased to "HYDE PK"
    norm = _strip_city_zip(clean_raw(text))
    norm = apply_suffix_map(norm, suffix_map)
    # Drop leading house / range / unit numbers
    norm = _HOUSE_PREFIX_RE.sub("", norm)
    norm = re.sub(r"^\d+[A-Z]?\s+", "", norm)
    toks = [t for t in norm.split() if t not in UNIT_TOKENS and t != ","]
    return " ".join(toks).strip()


def parse_components(
    value: Any,
    suffix_map: Optional[Dict[str, str]] = None,
) -> AddressParts:
    suffix_map = suffix_map or {}
    raw = "" if value is None else str(value)
    cleaned = clean_raw(raw)
    used_postal = False
    house: Optional[int] = None
    road = ""

    # Always prefer local primary house from cleaned text (handles 6-8 / 6 8 / 37R)
    house = primary_house_number(cleaned)

    if _POSTAL_OK and cleaned:
        try:
            try:
                variants = _postal_expand(cleaned) or [cleaned]
            except Exception:
                variants = [cleaned]
            best = variants[0] if variants else cleaned
            parsed = dict(_postal_parse(best))
            if house is None:
                hn = parsed.get("house_number") or ""
                house = primary_house_number(str(hn))
            road = (parsed.get("road") or "").upper().strip()
            used_postal = True
            # If postal "road" still starts with leftover numbers, fall back
            if not road or re.match(r"^\d", road):
                road = _road_fallback(cleaned, suffix_map)
        except Exception:
            road = _road_fallback(cleaned, suffix_map)
    else:
        road = _road_fallback(cleaned, suffix_map)

    road = apply_suffix_map(road, suffix_map)
    # Strip any residual leading house tokens from road
    road = _HOUSE_PREFIX_RE.sub("", road).strip()
    road = re.sub(r"^\d+[A-Z]?\s+", "", road).strip()
    key = street_key(road, suffix_map)
    return AddressParts(
        raw=raw,
        cleaned=cleaned,
        house_number=house,
        road=road,
        street_key=key,
        used_postal=used_postal,
    )


def same_dwelling(prop: AddressParts, mail: AddressParts) -> bool:
    if prop.house_number is None or mail.house_number is None:
        return False
    if prop.house_number != mail.house_number:
        return False
    if not prop.street_key or not mail.street_key:
        return False
    return prop.street_key == mail.street_key


def adjacent_dwelling(
    prop: AddressParts,
    mail: AddressParts,
    delta: int,
) -> bool:
    if not prop.street_key or not mail.street_key:
        return False
    if prop.street_key != mail.street_key:
        return False
    if prop.house_number is None or mail.house_number is None:
        return False
    return abs(prop.house_number - mail.house_number) <= delta


def analyze_absentee_normalized(
    property_address: Any,
    mail_street: Any,
    *,
    suffix_map: Dict[str, str],
    adjacent_delta: int,
) -> Tuple[bool, bool, List[str]]:
    """Return (clean_absentee, adjacent_lot, notes)."""
    notes: List[str] = []
    mail = parse_components(mail_street, suffix_map)
    if not mail.cleaned:
        return False, False, ["mail_missing"]

    prop = parse_components(property_address, suffix_map)
    tag = "postal_norm" if (prop.used_postal or mail.used_postal) else "local_norm"

    if same_dwelling(prop, mail):
        return False, False, [f"owner_occupied_same_street_address:{tag}"]

    if adjacent_dwelling(prop, mail, adjacent_delta):
        notes.append(f"adjacent-lot owner (±{adjacent_delta}):{tag}")
        return False, True, notes

    if "PO BOX" in mail.cleaned or "P O BOX" in mail.cleaned:
        notes.append("clean_absentee:PO_BOX")
        return True, False, notes

    notes.append(f"clean_absentee:mail_elsewhere:{tag}")
    return True, False, notes
