from __future__ import annotations

"""Heizlast project storage, OCR extraction and deterministic calculations.

The calculation core follows the simplified DIN EN 12831 workflow represented
in the provided example PDFs: room data is collected first, every envelope
component is converted into a transmission loss, optional ventilation losses are
added, and all room results are summed into a printable building report.
"""

import base64
import csv
import io
import json
import re
import uuid
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pypdfium2 as pdfium
from PIL import Image
from pypdf import PdfReader
from werkzeug.utils import secure_filename

from src.config import get_settings
from src.database import get_state, set_state
from src.mammouth import MammouthAPIError, MammouthClient
from src.model_catalog import resolve_heatload_model_id
from src.tools import hybrid_search


PROJECT_STATE_PREFIX = "heizlast_projects"
CLIMATE_DATA_FILENAME = "bwp_klimadaten.csv"
CLIMATE_DATA_SOURCE = "bwp_klimadaten.csv"
CLIMATE_DATA_IMAGE_DIR = "default_data"
CLIMATE_CSV_MANAGED_FIELDS = {
    "city",
    "climate_reference_city",
    "outside_temperature_c",
    "annual_mean_temperature_c",
    "heating_period_mean_temperature_c",
    "climate_altitude_m",
    "climate_zone",
    "climate_lat",
    "climate_lon",
    "climate_data_source",
}
CLIMATE_AI_FALLBACK_FIELDS = CLIMATE_CSV_MANAGED_FIELDS - {"climate_data_source"}
_CLIMATE_DATA_CACHE_SIGNATURE: tuple[str, int, int] | None = None
_CLIMATE_DATA_CACHE_ROWS: dict[str, dict] = {}
MAX_VISION_PAGES = 24
MAX_VISION_IMAGE_EDGE_PX = 4200
MIN_VISION_IMAGE_EDGE_PX = 1400
MAX_VISION_IMAGE_BYTES = 650 * 1024
MAX_VISION_BATCH_BYTES = 700 * 1024
MAX_VISION_BATCH_IMAGES = 2
MAX_PDF_RENDER_SCALE = 3.0
VISION_IMAGE_JPEG_QUALITIES = (88, 82, 76, 70, 64, 58, 52, 46)
GROUND_ANNUAL_VARIATION_FACTOR = 1.45
ROOM_AREA_PATTERN = re.compile(r"(?P<area>\d{1,3}(?:[.,]\d{1,2})?)\s*m(?:2|²)", re.IGNORECASE)
POSTAL_CODE_PATTERN = re.compile(r"\b(?P<postal_code>\d{5})\b")
ROOM_NAME_BLOCKLIST = {
    "garage",
    "garagen",
    "doppelgarage",
    "zufahrt",
    "stellplatz",
    "carport",
    "terrasse",
    "balkon",
    "rasenfläche",
    "rasenflaeche",
    "sickerschacht",
    "rv-schacht",
}
FLOOR_LABELS = {
    "untergeschoss": "Untergeschoss",
    "kellergeschoss": "Untergeschoss",
    "erdgeschoss": "Erdgeschoss",
    "obergeschoss": "Obergeschoss",
    "dachgeschoss": "Dachgeschoss",
}
UNKNOWN_FLOOR_SORT_ORDER = 10_000


@dataclass(frozen=True)
class VisionImage:
    label: str
    data_url: str
    byte_size: int
    width_px: int
    height_px: int


@dataclass(frozen=True)
class PdfTextItem:
    page: int
    x: float
    y: float
    font_size: float
    text: str

DEFAULT_BUILDING = {
    "project_name": "Neue Heizlastberechnung",
    "project_number": "",
    "customer": "",
    "contact_person": "",
    "address": "",
    "postal_code": "",
    "city": "",
    "calculation_date": "",
    "climate_reference_city": "",
    "climate_zone": "",
    "climate_altitude_m": None,
    "heating_period_mean_temperature_c": None,
    "climate_lat": None,
    "climate_lon": None,
    "climate_data_source": "",
    "building_length_m": None,
    "building_width_m": None,
    "building_height_m": None,
    "number_of_storeys": None,
    "gross_floor_area_m2": None,
    "envelope_area_m2": None,
    "external_volume_m3": None,
    "internal_volume_m3": None,
    "design_inside_temperature_c": 20.0,
    "outside_temperature_c": -13.7,
    "annual_mean_temperature_c": 8.8,
    "thermal_bridge_u": 0.10,
    "ventilation_enabled": False,
    "building_type": "single_family",
    "api_building_type": 1,
    "construction_type": "massive",
    "age_class": 8,
    "airtightness": "medium",
    "air_tightness": 2,
    "n50_h": 6.0,
    "shielding_class": "normal",
    "shielding_coefficient": 0.02,
    "height_correction": 1.0,
    "thermal_capacity_wh_m3k": 50.0,
    "ground_depth_m": None,
    "groundwater_depth_m": 5.0,
    "ground_perimeter_m": None,
    "ground_reduction_factor": 0.33,
    "ground_annual_variation_factor": GROUND_ANNUAL_VARIATION_FACTOR,
    "groundwater_factor": 1.0,
}

DEFAULT_U_VALUES = {
    "exterior_wall": 0.24,
    "roof": 0.24,
    "ceiling": 0.24,
    "floor": 0.24,
    "ground": 0.24,
    "window": 1.30,
    "exterior_door": 1.80,
    "interior_wall": 0.30,
    "interior_door": 1.30,
}

COMPONENT_TYPE_DEFAULTS = {
    "AW": {"label": "Außenwand", "boundary": "outside", "u_value": DEFAULT_U_VALUES["exterior_wall"]},
    "AF": {"label": "Außenfenster", "boundary": "outside", "u_value": DEFAULT_U_VALUES["window"]},
    "AT": {"label": "Außentür", "boundary": "outside", "u_value": DEFAULT_U_VALUES["exterior_door"]},
    "DA": {"label": "Dach", "boundary": "outside", "u_value": DEFAULT_U_VALUES["roof"]},
    "DE": {"label": "Decke", "boundary": "heated", "u_value": DEFAULT_U_VALUES["ceiling"]},
    "FB": {"label": "Fußboden", "boundary": "heated", "u_value": DEFAULT_U_VALUES["floor"]},
    "BE": {"label": "Erdreich", "boundary": "ground", "u_value": DEFAULT_U_VALUES["ground"]},
    "IW": {"label": "Innenwand", "boundary": "heated", "u_value": DEFAULT_U_VALUES["interior_wall"]},
    "IT": {"label": "Innentür", "boundary": "heated", "u_value": DEFAULT_U_VALUES["interior_door"]},
}

ROOM_TEMPERATURE_DEFAULTS = {
    "bad": 24.0,
    "badezimmer": 24.0,
    "dusche": 24.0,
    "wc": 20.0,
    "kueche": 20.0,
    "kuche": 20.0,
    "wohnen": 20.0,
    "essen": 20.0,
    "schlafen": 20.0,
    "kind": 20.0,
    "buero": 20.0,
    "flur": 15.0,
    "treppe": 15.0,
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _project_key(username: str) -> str:
    return f"{PROJECT_STATE_PREFIX}:{username}"


def _to_float(value: Any, default: float = 0.0) -> float:
    if value is None or value == "":
        return default
    if isinstance(value, (int, float)):
        return float(value)

    raw = str(value).strip().replace(" ", "")
    if "," in raw and "." in raw:
        # Use the rightmost separator as decimal mark and treat the other as
        # thousands separator.
        if raw.rfind(",") > raw.rfind("."):
            normalized = raw.replace(".", "").replace(",", ".")
        else:
            normalized = raw.replace(",", "")
    elif "," in raw:
        normalized = raw.replace(".", "").replace(",", ".")
    elif raw.count(".") > 1:
        normalized = raw.replace(".", "")
    else:
        normalized = raw

    try:
        return float(normalized)
    except ValueError:
        try:
            return float(str(value).strip().replace(",", "."))
        except ValueError:
            return default


def _optional_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    return _to_float(value)


def _has_value(value: Any) -> bool:
    return value is not None and str(value).strip() != ""


def _normalize_postal_code(value: Any) -> str:
    match = POSTAL_CODE_PATTERN.search(str(value or ""))
    return match.group("postal_code") if match else ""


def _postal_code_from_values(*values: Any) -> str:
    for value in values:
        postal_code = _normalize_postal_code(value)
        if postal_code:
            return postal_code
    return ""


def _clean_title_part(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip(" ,;")


def _is_default_building_value(building: dict, key: str) -> bool:
    current = building.get(key)
    default = DEFAULT_BUILDING.get(key)
    if current in (None, ""):
        return True
    if isinstance(default, (int, float)):
        return abs(_to_float(current, default) - float(default)) < 0.001
    return current == default


def _climate_data_path() -> Path | None:
    app_root = Path(__file__).resolve().parents[1]
    candidates = [
        get_settings().data_dir / CLIMATE_DATA_FILENAME,
        app_root / "data" / CLIMATE_DATA_FILENAME,
        app_root / CLIMATE_DATA_IMAGE_DIR / CLIMATE_DATA_FILENAME,
    ]
    seen: set[Path] = set()
    for candidate in candidates:
        resolved = candidate.resolve()
        if resolved in seen:
            continue
        seen.add(resolved)
        if resolved.exists():
            return resolved
    return None


def _load_climate_data() -> dict[str, dict]:
    global _CLIMATE_DATA_CACHE_ROWS, _CLIMATE_DATA_CACHE_SIGNATURE

    path = _climate_data_path()
    if path is None:
        _CLIMATE_DATA_CACHE_SIGNATURE = None
        _CLIMATE_DATA_CACHE_ROWS = {}
        return {}

    try:
        stat = path.stat()
    except OSError:
        _CLIMATE_DATA_CACHE_SIGNATURE = None
        _CLIMATE_DATA_CACHE_ROWS = {}
        return {}

    signature = (str(path), stat.st_mtime_ns, stat.st_size)
    if _CLIMATE_DATA_CACHE_SIGNATURE == signature:
        return _CLIMATE_DATA_CACHE_ROWS

    rows: dict[str, dict] = {}
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle, delimiter=";")
            for row in reader:
                postal_code = _normalize_postal_code(row.get("plz"))
                if not postal_code:
                    continue
                rows[postal_code] = {
                    "postal_code": postal_code,
                    "city": str(row.get("ort") or "").strip(),
                    "annual_mean_temperature_c": _optional_float(row.get("jahresmitteltemperatur_c")),
                    "heating_period_mean_temperature_c": _optional_float(
                        row.get("heizperiodenmitteltemperatur_c"),
                    ),
                    "outside_temperature_c": _optional_float(row.get("norm_aussentemperatur_c")),
                    "climate_altitude_m": _optional_float(row.get("hoehe_m")),
                    "climate_zone": str(row.get("klimazone") or "").strip(),
                    "climate_lat": _optional_float(row.get("lat")),
                    "climate_lon": _optional_float(row.get("lon")),
                }
    except OSError:
        _CLIMATE_DATA_CACHE_SIGNATURE = None
        _CLIMATE_DATA_CACHE_ROWS = {}
        return {}
    _CLIMATE_DATA_CACHE_SIGNATURE = signature
    _CLIMATE_DATA_CACHE_ROWS = rows
    return rows


def _climate_entry_value(entry: dict | None, key: str) -> Any:
    if not entry:
        return None
    if key == "climate_reference_city":
        return entry.get("city")
    if key == "climate_data_source":
        return CLIMATE_DATA_SOURCE
    return entry.get(key)


def _assign_climate_value(building: dict, key: str, value: Any, force: bool) -> None:
    if value is None or value == "":
        return
    if (
        force
        or not _has_value(building.get(key))
        or (not building.get("climate_data_source") and _is_default_building_value(building, key))
    ):
        building[key] = value


def _apply_climate_data(project: dict, force: bool = False) -> dict | None:
    building = project.setdefault("building", {})
    postal_code = _postal_code_from_values(
        building.get("postal_code"),
        building.get("address"),
        building.get("city"),
        building.get("project_name"),
        project.get("title"),
    )
    if not postal_code:
        return None

    entry = _load_climate_data().get(postal_code)
    if not entry:
        return None

    building["postal_code"] = postal_code
    if (force or not _has_value(building.get("city"))) and entry.get("city"):
        building["city"] = entry["city"]
    building["climate_reference_city"] = entry.get("city") or ""

    _assign_climate_value(building, "outside_temperature_c", entry.get("outside_temperature_c"), force)
    _assign_climate_value(building, "annual_mean_temperature_c", entry.get("annual_mean_temperature_c"), force)
    _assign_climate_value(
        building,
        "heating_period_mean_temperature_c",
        entry.get("heating_period_mean_temperature_c"),
        force,
    )
    _assign_climate_value(building, "climate_altitude_m", entry.get("climate_altitude_m"), force)
    _assign_climate_value(building, "climate_zone", entry.get("climate_zone"), force)
    _assign_climate_value(building, "climate_lat", entry.get("climate_lat"), force)
    _assign_climate_value(building, "climate_lon", entry.get("climate_lon"), force)
    building["climate_data_source"] = CLIMATE_DATA_SOURCE
    return entry


def _apply_extracted_climate_fallbacks(
    building: dict,
    climate_entry: dict | None,
    extracted_climate_values: dict[str, Any],
) -> None:
    for key, value in extracted_climate_values.items():
        if key not in CLIMATE_AI_FALLBACK_FIELDS or value in (None, ""):
            continue
        csv_value = _climate_entry_value(climate_entry, key)
        if csv_value is None or csv_value == "":
            building[key] = value


def get_climate_data(postal_code: str) -> dict:
    normalized = _normalize_postal_code(postal_code)
    if not normalized:
        raise ValueError("Bitte eine fuenfstellige PLZ angeben.")

    entry = _load_climate_data().get(normalized)
    if not entry:
        raise ValueError(f"Keine Klimadaten fuer PLZ {normalized} gefunden.")
    return deepcopy(entry) | {"climate_data_source": CLIMATE_DATA_SOURCE}


def _project_title_from_building(building: dict) -> str:
    address = _clean_title_part(building.get("address"))
    postal_code = _normalize_postal_code(building.get("postal_code"))
    customer = _clean_title_part(building.get("customer"))
    parts = []
    if address:
        parts.append(address)
    if postal_code and postal_code not in address:
        parts.append(postal_code)
    if customer:
        parts.append(customer)
    return ", ".join(parts)


def _apply_project_title_from_building(project: dict) -> None:
    building = project.setdefault("building", {})
    title = _project_title_from_building(building)
    if not title:
        return
    project["title"] = title
    building["project_name"] = title


def _to_int(value: Any, default: int = 0) -> int:
    optional = _optional_float(value)
    if optional is None:
        return default
    return int(round(optional))


def _round(value: float, digits: int = 2) -> float:
    return round(float(value), digits)


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}"


def _state_payload(username: str) -> dict:
    return get_state(_project_key(username)) or {"projects": []}


def _save_state(username: str, projects: list[dict]) -> None:
    set_state(_project_key(username), {"projects": projects})


def _blank_project(username: str, title: str) -> dict:
    now = _now()
    project_id = _new_id("hl")
    return {
        "id": project_id,
        "username": username,
        "title": title or "Neue Heizlastberechnung",
        "created_at": now,
        "updated_at": now,
        "building": deepcopy(DEFAULT_BUILDING) | {"project_name": title or "Neue Heizlastberechnung"},
        "rooms": [],
        "manual_context": "",
        "rag_context": "",
        "selected_model": "",
        "plan_files": [],
        "extraction": {"status": "empty", "raw_text": "", "notes": []},
    }


def _room_temperature(room: dict) -> float:
    explicit = _optional_float(room.get("indoor_temperature_c"))
    if explicit is not None:
        return explicit

    haystack = f"{room.get('name', '')} {room.get('room_type', '')}".lower()
    for marker, temperature in ROOM_TEMPERATURE_DEFAULTS.items():
        if marker in haystack:
            return temperature
    return 20.0


def _normalized_name(value: Any) -> str:
    text = str(value or "").strip().lower()
    text = text.replace("ä", "ae").replace("ö", "oe").replace("ü", "ue").replace("ß", "ss")
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def _floor_sort_order(value: Any) -> int:
    floor = _normalized_name(value)
    if not floor:
        return UNKNOWN_FLOOR_SORT_ORDER

    basement_match = re.search(r"\b(\d+)\s*(?:ug|untergeschoss|kellergeschoss|kg)\b", floor)
    if basement_match:
        return -int(basement_match.group(1))
    if floor in {"ug", "kg"} or "untergeschoss" in floor or "kellergeschoss" in floor or "keller" in floor:
        return -1

    if floor == "eg" or "erdgeschoss" in floor:
        return 0

    upper_match = re.search(r"\b(\d+)\s*(?:og|obergeschoss)\b", floor)
    if upper_match:
        return int(upper_match.group(1))
    if floor == "og" or "obergeschoss" in floor:
        return 1

    if floor == "sg" or "staffelgeschoss" in floor:
        return 800
    if floor == "dg" or "dachgeschoss" in floor:
        return 900

    return UNKNOWN_FLOOR_SORT_ORDER


def _sort_rooms_by_floor(rooms: list[dict]) -> list[dict]:
    return [
        room
        for _, room in sorted(
            enumerate(rooms),
            key=lambda indexed_room: (_floor_sort_order(indexed_room[1].get("floor")), indexed_room[0]),
        )
    ]


def _is_excluded_room_name(name: Any) -> bool:
    normalized = _normalized_name(name)
    return any(marker in normalized for marker in ROOM_NAME_BLOCKLIST)


def _looks_like_room_name(text: str) -> bool:
    value = text.strip()
    if not value or ROOM_AREA_PATTERN.search(value):
        return False
    lowered = value.lower()
    if lowered == "rr" or re.fullmatch(r"r{2,}", lowered):
        return False
    if any(token in lowered for token in ["rfb", "ffb", "brh", "dn", "pvc", "m 1:", "st.", "ok strasse"]):
        return False
    if re.fullmatch(r"[-+±()0-9.,/%\s]+", value):
        return False
    return bool(re.search(r"[A-Za-zÄÖÜäöüß]", value))


def _room_type_from_name(name: str) -> str:
    normalized = _normalized_name(name)
    if "bad" in normalized or "dusche" in normalized:
        return "Bad"
    if "wc" in normalized:
        return "WC"
    if "kueche" in normalized or "kuche" in normalized:
        return "Küche"
    if "wohnen" in normalized or "essen" in normalized:
        return "Wohnen"
    if "kind" in normalized:
        return "Kind"
    if "eltern" in normalized or "schlafen" in normalized:
        return "Schlafen"
    if "buero" in normalized or "büro" in normalized:
        return "Büro"
    if "flur" in normalized or "treppe" in normalized:
        return "Verkehr"
    if "heizen" in normalized or "hauswirtschaft" in normalized or "speis" in normalized:
        return "Nebenraum"
    if "keller" in normalized:
        return "Keller"
    return "Raum"


def _api_room_type(room: dict) -> int:
    explicit = _to_int(room.get("api_room_type"), 0)
    if explicit in {1, 2, 3, 4, 5}:
        return explicit

    haystack = _normalized_name(f"{room.get('name', '')} {room.get('room_type', '')}")
    if "bad" in haystack or "dusche" in haystack:
        return 3
    if "kueche" in haystack or "kuche" in haystack:
        return 2
    if "wc" in haystack or "flur" in haystack or "treppe" in haystack or "abstell" in haystack:
        return 5
    if "innenliegend" in haystack or "fensterlos" in haystack:
        return 4
    if any(marker in haystack for marker in ["wohnen", "essen", "schlafen", "kind", "buero", "buro"]):
        return 1
    return 5


def _wall_orientation_count(components: list[dict], component_types: set[str]) -> int:
    orientations = {
        str(component.get("orientation") or "").strip().upper()
        for component in components
        if str(component.get("type") or "").upper() in component_types and str(component.get("orientation") or "").strip()
    }
    if orientations:
        return len(orientations)
    return sum(1 for component in components if str(component.get("type") or "").upper() in component_types)


def _floor_adjacency(room: dict) -> str:
    value = str(room.get("floor_adjacency") or "").strip().lower()
    if value in {"unheated", "heated", "ground"}:
        return value
    floor = _normalized_name(room.get("floor"))
    if "untergeschoss" in floor or "keller" in floor:
        return "ground"
    return "heated"


def _ceiling_adjacency(room: dict) -> str:
    value = str(room.get("ceiling_adjacency") or "").strip().lower()
    if value in {"unheated", "heated", "outside"}:
        return value
    floor = _normalized_name(room.get("floor"))
    if "obergeschoss" in floor or "dachgeschoss" in floor or "dg" in floor:
        return "outside"
    return "heated"


def _component_defaults(component_type: str) -> dict:
    return COMPONENT_TYPE_DEFAULTS.get(str(component_type or "").upper(), {})


def _normalize_component(component: dict, building: dict) -> dict:
    component = dict(component or {})
    component_type = str(component.get("type") or "AW").upper()
    defaults = _component_defaults(component_type)
    boundary = component.get("boundary") or defaults.get("boundary") or "outside"

    normalized = {
        "id": component.get("id") or _new_id("bauteil"),
        "orientation": str(component.get("orientation") or "").upper(),
        "type": component_type,
        "label": component.get("label") or defaults.get("label") or component_type,
        "count": _to_float(component.get("count"), 1.0) or 1.0,
        "area_mode": str(component.get("area_mode") or "direct"),
        "predefined_thermal_transmittance_id": _to_int(component.get("predefined_thermal_transmittance_id"), 0),
        "additional_insulation_cm": _to_int(component.get("additional_insulation_cm"), 0),
        "width_m": _optional_float(component.get("width_m")),
        "height_m": _optional_float(component.get("height_m")),
        "gross_area_m2": _optional_float(component.get("gross_area_m2")),
        "deduction_area_m2": _to_float(component.get("deduction_area_m2"), 0.0),
        "area_m2": _optional_float(component.get("area_m2")),
        "boundary": boundary,
        "adjacent_temperature_c": _optional_float(component.get("adjacent_temperature_c")),
        "u_value": _to_float(component.get("u_value"), defaults.get("u_value", 0.30)),
        "thermal_bridge_u": _to_float(
            component.get("thermal_bridge_u"),
            0.0 if boundary == "heated" else _to_float(building.get("thermal_bridge_u"), 0.10),
        ),
        "correction_factor": _optional_float(component.get("correction_factor")),
    }
    return normalized


def _normalize_room(room: dict, building: dict) -> dict:
    room = dict(room or {})
    area = _optional_float(room.get("area_m2"))
    width = _optional_float(room.get("width_m"))
    length = _optional_float(room.get("length_m"))
    height = _to_float(room.get("height_m"), 2.50)
    if area is None and width and length:
        area = width * length

    volume = _optional_float(room.get("volume_m3"))
    if volume is None and area is not None:
        volume = area * height
    components = [
        _normalize_component(component, building)
        for component in room.get("components", [])
        if isinstance(component, dict)
    ]
    construction_type = str(room.get("construction_type") or building.get("construction_type") or "massive")
    age_class = _to_int(room.get("age_class"), _to_int(building.get("age_class"), 8))
    explicit_exterior_walls = _optional_float(room.get("number_of_exterior_walls"))
    explicit_interior_walls = _optional_float(room.get("number_of_interior_walls"))
    exterior_walls = (
        min(max(int(round(explicit_exterior_walls)), 1), 4)
        if explicit_exterior_walls is not None
        else min(max(_wall_orientation_count(components, {"AW", "AF", "AT"}), 1), 4)
    )
    interior_walls = (
        min(max(int(round(explicit_interior_walls)), 0), 2)
        if explicit_interior_walls is not None
        else min(_wall_orientation_count(components, {"IW", "IT"}), 2)
    )

    return {
        "id": room.get("id") or _new_id("raum"),
        "floor": str(room.get("floor") or ""),
        "room_number": str(room.get("room_number") or ""),
        "name": str(room.get("name") or "Raum"),
        "room_type": str(room.get("room_type") or ""),
        "api_room_type": _api_room_type(room),
        "construction_type": construction_type,
        "age_class": age_class,
        "number_of_exterior_walls": exterior_walls,
        "number_of_interior_walls": interior_walls,
        "floor_adjacency": _floor_adjacency(room),
        "ceiling_adjacency": _ceiling_adjacency(room),
        "indoor_temperature_c": _room_temperature(room),
        "width_m": width,
        "length_m": length,
        "area_m2": _round(area or 0.0),
        "height_m": _round(height),
        "volume_m3": _round(volume or 0.0),
        "min_air_change_h": _to_float(room.get("min_air_change_h"), 0.5),
        "mechanical_supply_m3h": _to_float(room.get("mechanical_supply_m3h"), 0.0),
        "mechanical_exhaust_m3h": _to_float(room.get("mechanical_exhaust_m3h"), 0.0),
        "supply_temperature_c": _optional_float(room.get("supply_temperature_c")),
        "additional_heatup_w": _to_float(room.get("additional_heatup_w"), 0.0),
        "components": components,
    }


def _normalize_project(project: dict) -> dict:
    project = dict(project or {})
    building = deepcopy(DEFAULT_BUILDING)
    building.update(project.get("building") or {})
    rooms = [_normalize_room(room, building) for room in project.get("rooms", []) if isinstance(room, dict)]

    normalized = {
        "id": project.get("id") or _new_id("hl"),
        "username": project.get("username") or "",
        "title": project.get("title") or building.get("project_name") or "Neue Heizlastberechnung",
        "created_at": project.get("created_at") or _now(),
        "updated_at": project.get("updated_at") or _now(),
        "building": building,
        "rooms": _sort_rooms_by_floor(rooms),
        "manual_context": str(project.get("manual_context") or ""),
        "rag_context": str(project.get("rag_context") or ""),
        "selected_model": str(project.get("selected_model") or ""),
        "plan_files": list(project.get("plan_files") or []),
        "extraction": project.get("extraction") or {"status": "empty", "raw_text": "", "notes": []},
    }
    _apply_climate_data(normalized, force=True)
    normalized["calculation"] = calculate_project(normalized)
    return normalized


def _component_area(component: dict) -> float:
    count = _to_float(component.get("count"), 1.0) or 1.0
    explicit = _optional_float(component.get("area_m2"))
    if explicit is not None:
        return max(explicit * count, 0.0)

    gross = _optional_float(component.get("gross_area_m2"))
    if gross is None:
        width = _optional_float(component.get("width_m"))
        height = _optional_float(component.get("height_m"))
        gross = width * height if width is not None and height is not None else 0.0

    deduction = _to_float(component.get("deduction_area_m2"), 0.0)
    return max((gross - deduction) * count, 0.0)


def _ground_temperature_factor(room_temp: float, outside_temp: float, building: dict) -> float:
    denominator = room_temp - outside_temp
    if abs(denominator) < 0.001:
        return 0.0

    annual_mean = _to_float(building.get("annual_mean_temperature_c"), DEFAULT_BUILDING["annual_mean_temperature_c"])
    fg2 = (room_temp - annual_mean) / denominator

    manual_fg2 = _optional_float(building.get("ground_reduction_factor"))
    default_fg2 = DEFAULT_BUILDING["ground_reduction_factor"]
    if manual_fg2 is not None and abs(manual_fg2 - default_fg2) > 0.005:
        fg2 = manual_fg2

    fg1 = _to_float(building.get("ground_annual_variation_factor"), GROUND_ANNUAL_VARIATION_FACTOR)
    groundwater = _to_float(building.get("groundwater_factor"), DEFAULT_BUILDING["groundwater_factor"])
    return max(fg1 * fg2 * groundwater, 0.0)


def _temperature_factor(component: dict, room_temp: float, outside_temp: float, building: dict) -> float:
    explicit = _optional_float(component.get("correction_factor"))
    if explicit is not None:
        return explicit

    boundary = component.get("boundary") or "outside"
    denominator = room_temp - outside_temp
    if abs(denominator) < 0.001:
        return 0.0

    if boundary == "outside":
        return 1.0
    if boundary == "ground":
        return _ground_temperature_factor(room_temp, outside_temp, building)

    adjacent = _optional_float(component.get("adjacent_temperature_c"))
    if adjacent is not None:
        return (room_temp - adjacent) / denominator
    if boundary == "unheated":
        return 0.30
    return 0.0


def _uses_thermal_bridge(component: dict) -> bool:
    return component.get("boundary") in {"outside", "unheated"}


def _ventilation_result(room: dict, building: dict, room_temp: float, outside_temp: float) -> dict:
    if not building.get("ventilation_enabled"):
        return {
            "enabled": False,
            "minimum_flow_m3h": 0.0,
            "infiltration_flow_m3h": 0.0,
            "thermal_flow_m3h": 0.0,
            "heat_loss_w": 0.0,
            "heat_loss_coefficient_wk": 0.0,
            "formula": "Lüftung deaktiviert: Phi_V = 0 W",
        }

    volume = _to_float(room.get("volume_m3"), 0.0)
    minimum_flow = _to_float(room.get("min_air_change_h"), 0.5) * volume
    infiltration_flow = (
        2
        * volume
        * _to_float(building.get("n50_h"), 6.0)
        * _to_float(building.get("shielding_coefficient"), 0.02)
        * _to_float(building.get("height_correction"), 1.0)
    )

    supply_flow = _to_float(room.get("mechanical_supply_m3h"), 0.0)
    exhaust_flow = _to_float(room.get("mechanical_exhaust_m3h"), 0.0)
    supply_temp = _optional_float(room.get("supply_temperature_c"))
    supply_factor = 1.0
    if supply_flow and supply_temp is not None and abs(room_temp - outside_temp) > 0.001:
        supply_factor = (room_temp - supply_temp) / (room_temp - outside_temp)

    mechanical_infiltration = max(exhaust_flow - supply_flow, 0.0)
    has_mechanical_ventilation = supply_flow > 0.0 or exhaust_flow > 0.0
    if has_mechanical_ventilation:
        thermal_flow = max(infiltration_flow + supply_flow * supply_factor + mechanical_infiltration, 0.0)
        formula = "Phi_V = 0,34 * (V_inf + V_su * f_v + V_mech,inf) * (theta_int - theta_e)"
    else:
        thermal_flow = max(minimum_flow, infiltration_flow)
        formula = "Phi_V = 0,34 * max(V_min, V_inf) * (theta_int - theta_e)"

    coefficient = 0.34 * thermal_flow
    heat_loss = coefficient * (room_temp - outside_temp)
    return {
        "enabled": True,
        "minimum_flow_m3h": _round(minimum_flow),
        "infiltration_flow_m3h": _round(infiltration_flow),
        "thermal_flow_m3h": _round(thermal_flow),
        "heat_loss_w": _round(heat_loss, 0),
        "heat_loss_coefficient_wk": _round(coefficient),
        "formula": formula,
    }


def calculate_project(project: dict) -> dict:
    building = project.get("building") or {}
    outside_temp = _to_float(building.get("outside_temperature_c"), -13.7)
    room_results = []
    totals = {
        "area_m2": 0.0,
        "volume_m3": 0.0,
        "envelope_area_m2": 0.0,
        "transmission_w": 0.0,
        "transmission_coefficient_wk": 0.0,
        "ventilation_w": 0.0,
        "ventilation_coefficient_wk": 0.0,
        "additional_heatup_w": 0.0,
        "standard_heat_load_w": 0.0,
        "norm_heat_load_w": 0.0,
        "transmission_by_boundary": {"outside": 0.0, "unheated": 0.0, "heated": 0.0, "ground": 0.0},
    }

    for room in project.get("rooms", []):
        room_temp = _to_float(room.get("indoor_temperature_c"), 20.0)
        delta_t = room_temp - outside_temp
        component_results = []
        transmission_w = 0.0
        coefficient_wk = 0.0
        boundary_totals = {"outside": 0.0, "unheated": 0.0, "heated": 0.0, "ground": 0.0}

        for component in room.get("components", []):
            area = _component_area(component)
            factor = _temperature_factor(component, room_temp, outside_temp, building)
            bridge = _to_float(component.get("thermal_bridge_u"), 0.0) if _uses_thermal_bridge(component) else 0.0
            corrected_u = _to_float(component.get("u_value"), 0.0) + bridge
            h_value = area * corrected_u * factor
            heat_loss = h_value * delta_t
            boundary = component.get("boundary") or "outside"
            transmission_w += heat_loss
            coefficient_wk += h_value
            boundary_totals[boundary] = boundary_totals.get(boundary, 0.0) + heat_loss

            component_results.append(
                {
                    "component_id": component.get("id"),
                    "label": component.get("label") or component.get("type"),
                    "orientation": component.get("orientation"),
                    "type": component.get("type"),
                    "boundary": boundary,
                    "width_m": _optional_float(component.get("width_m")),
                    "height_m": _optional_float(component.get("height_m")),
                    "gross_area_m2": _optional_float(component.get("gross_area_m2")),
                    "deduction_area_m2": _round(_to_float(component.get("deduction_area_m2"), 0.0)),
                    "area_m2": _round(area),
                    "u_value": _round(_to_float(component.get("u_value"), 0.0)),
                    "thermal_bridge_u": _round(bridge),
                    "adjacent_temperature_c": _optional_float(component.get("adjacent_temperature_c")),
                    "area_mode": component.get("area_mode") or "direct",
                    "predefined_thermal_transmittance_id": _to_int(
                        component.get("predefined_thermal_transmittance_id"),
                        0,
                    ),
                    "additional_insulation_cm": _to_int(component.get("additional_insulation_cm"), 0),
                    "corrected_u_w_m2k": _round(corrected_u),
                    "temperature_factor": _round(factor, 3),
                    "heat_loss_coefficient_wk": _round(h_value),
                    "heat_loss_w": _round(heat_loss, 0),
                    "formula": "Phi_T,k = A_k * (U_k + DeltaU_WB) * f * (theta_int - theta_e)",
                }
            )

        ventilation = _ventilation_result(room, building, room_temp, outside_temp)
        standard = transmission_w + ventilation["heat_loss_w"]
        additional = _to_float(room.get("additional_heatup_w"), 0.0)
        norm_heat_load = standard + max(additional, 0.0)
        area = _to_float(room.get("area_m2"), 0.0)
        volume = _to_float(room.get("volume_m3"), 0.0)

        room_results.append(
            {
                "room_id": room.get("id"),
                "room_number": room.get("room_number"),
                "name": room.get("name"),
                "floor": room.get("floor"),
                "indoor_temperature_c": _round(room_temp, 1),
                "transmission_w": _round(transmission_w, 0),
                "transmission_coefficient_wk": _round(coefficient_wk),
                "ventilation": ventilation,
                "standard_heat_load_w": _round(standard, 0),
                "additional_heatup_w": _round(additional, 0),
                "norm_heat_load_w": _round(norm_heat_load, 0),
                "specific_w_m2": _round(norm_heat_load / area, 1) if area else 0.0,
                "specific_w_m3": _round(norm_heat_load / volume, 1) if volume else 0.0,
                "boundary_totals_w": {key: _round(value, 0) for key, value in boundary_totals.items()},
                "components": component_results,
            }
        )

        totals["area_m2"] += area
        totals["volume_m3"] += volume
        totals["envelope_area_m2"] += sum(
            _component_area(component)
            for component in room.get("components", [])
            if component.get("boundary") in {"outside", "unheated", "ground"}
        )
        totals["transmission_w"] += transmission_w
        totals["transmission_coefficient_wk"] += coefficient_wk
        totals["ventilation_w"] += ventilation["heat_loss_w"]
        totals["ventilation_coefficient_wk"] += ventilation["heat_loss_coefficient_wk"]
        totals["additional_heatup_w"] += max(additional, 0.0)
        for key, value in boundary_totals.items():
            totals["transmission_by_boundary"][key] = totals["transmission_by_boundary"].get(key, 0.0) + value

    totals["standard_heat_load_w"] = totals["transmission_w"] + totals["ventilation_w"]
    totals["norm_heat_load_w"] = totals["standard_heat_load_w"] + totals["additional_heatup_w"]

    return {
        "generated_at": _now(),
        "formulas": [
            "H_T,ie = Summe(A_k * (U_k + DeltaU_WB)) für Bauteile an Außenluft",
            "H_T,iue = Summe(A_k * (U_k + DeltaU_WB) * b_u) für unbeheizte Nachbarräume",
            "H_T,ij = Summe(A_k * U_k * f_ij) für beheizte Nachbarräume",
            "Phi_T = H_T * (theta_int - theta_e)",
            "V_inf = 2 * V_R * n50 * e * epsilon",
            "V_min = n_min * V_R",
            "Phi_V = 0,34 * V_th * (theta_int - theta_e)",
            "H_T,ig = f_g1 * f_g2 * Summe(A_k * U_equiv,k) * G_W",
            "Phi_HL = Phi_T + Phi_V + max(Phi_comf, Phi_hu)",
        ],
        "rooms": room_results,
        "summary": {
            "area_m2": _round(totals["area_m2"]),
            "volume_m3": _round(totals["volume_m3"]),
            "internal_volume_m3": _round(
                _to_float(building.get("internal_volume_m3"), totals["volume_m3"]),
            ),
            "external_volume_m3": _round(
                _to_float(building.get("external_volume_m3"), totals["volume_m3"]),
            ),
            "envelope_area_m2": _round(
                _to_float(building.get("envelope_area_m2"), totals["envelope_area_m2"]),
            ),
            "transmission_w": _round(totals["transmission_w"], 0),
            "transmission_coefficient_wk": _round(totals["transmission_coefficient_wk"], 0),
            "ventilation_w": _round(totals["ventilation_w"], 0),
            "ventilation_coefficient_wk": _round(totals["ventilation_coefficient_wk"], 0),
            "heat_loss_coefficient_wk": _round(
                totals["transmission_coefficient_wk"] + totals["ventilation_coefficient_wk"],
                0,
            ),
            "additional_heatup_w": _round(totals["additional_heatup_w"], 0),
            "standard_heat_load_w": _round(totals["standard_heat_load_w"], 0),
            "norm_heat_load_w": _round(totals["norm_heat_load_w"], 0),
            "specific_w_m2": _round(totals["norm_heat_load_w"] / totals["area_m2"], 1)
            if totals["area_m2"]
            else 0.0,
            "specific_w_m3": _round(totals["norm_heat_load_w"] / totals["volume_m3"], 1)
            if totals["volume_m3"]
            else 0.0,
            "transmission_by_boundary_w": {
                key: _round(value, 0) for key, value in totals["transmission_by_boundary"].items()
            },
        },
    }


def list_projects(username: str) -> list[dict]:
    projects = [_normalize_project(project) for project in _state_payload(username).get("projects", [])]
    return [
        {
            "id": project["id"],
            "title": project["title"],
            "updated_at": project["updated_at"],
            "room_count": len(project["rooms"]),
            "norm_heat_load_w": project["calculation"]["summary"]["norm_heat_load_w"],
        }
        for project in sorted(projects, key=lambda item: item["updated_at"], reverse=True)
    ]


def create_project(username: str, title: str = "Neue Heizlastberechnung") -> dict:
    payload = _state_payload(username)
    projects = payload.get("projects", [])
    project = _normalize_project(_blank_project(username, title))
    projects.append(project)
    _save_state(username, projects)
    return project


def get_project(username: str, project_id: str) -> dict:
    for project in _state_payload(username).get("projects", []):
        if project.get("id") == project_id:
            return _normalize_project(project)
    raise ValueError("Heizlast-Projekt nicht gefunden.")


def _replace_project(username: str, project: dict) -> dict:
    payload = _state_payload(username)
    projects = payload.get("projects", [])
    for index, existing in enumerate(projects):
        if existing.get("id") == project.get("id"):
            project["updated_at"] = _now()
            projects[index] = _normalize_project(project)
            _save_state(username, projects)
            return projects[index]
    raise ValueError("Heizlast-Projekt nicht gefunden.")


def update_project(username: str, project_id: str, patch: dict) -> dict:
    current = get_project(username, project_id)
    incoming = deepcopy(patch.get("project") if "project" in patch else patch)
    incoming["id"] = current["id"]
    incoming["username"] = username
    incoming["created_at"] = current["created_at"]
    incoming.setdefault("plan_files", current.get("plan_files", []))
    incoming.setdefault("extraction", current.get("extraction", {}))
    _apply_climate_data(incoming, force=True)
    _apply_project_title_from_building(incoming)

    incoming_project_name = _clean_title_part((incoming.get("building") or {}).get("project_name"))
    if incoming_project_name:
        incoming["title"] = incoming_project_name
    return _replace_project(username, incoming)


def delete_project(username: str, project_id: str) -> dict:
    payload = _state_payload(username)
    projects = payload.get("projects", [])
    remaining = [project for project in projects if project.get("id") != project_id]
    if len(remaining) == len(projects):
        raise ValueError("Heizlast-Projekt nicht gefunden.")
    _save_state(username, remaining)
    return {"id": project_id, "deleted": True}


def _extract_pdf_text_items(path: Path) -> list[PdfTextItem]:
    items: list[PdfTextItem] = []
    try:
        reader = PdfReader(str(path))
    except Exception:
        return items

    for page_index, page in enumerate(reader.pages[:MAX_VISION_PAGES]):
        def visitor(text, cm, tm, font_dict, font_size):
            for line in str(text or "").splitlines():
                cleaned = line.strip()
                if cleaned:
                    items.append(
                        PdfTextItem(
                            page=page_index + 1,
                            x=float(tm[4]),
                            y=float(tm[5]),
                            font_size=float(font_size),
                            text=cleaned,
                        )
                    )

        try:
            page.extract_text(visitor_text=visitor)
        except Exception:
            continue
    return items


def _floor_markers_from_text(items: list[PdfTextItem]) -> dict[int, list[tuple[float, str]]]:
    markers_by_page: dict[int, list[tuple[float, str]]] = {}
    for item in items:
        normalized = _normalized_name(item.text)
        for marker, label in FLOOR_LABELS.items():
            if marker in normalized and item.font_size >= 10:
                markers_by_page.setdefault(item.page, []).append((item.x, label))
    return {page: sorted(markers) for page, markers in markers_by_page.items()}


def _floor_for_text_item(item: PdfTextItem, floor_markers: dict[int, list[tuple[float, str]]]) -> str:
    markers = floor_markers.get(item.page) or []
    if not markers:
        return ""
    return min(markers, key=lambda marker: abs(marker[0] - item.x))[1]


def _room_candidates_from_pdf_text(path: Path) -> list[dict]:
    items = _extract_pdf_text_items(path)
    floor_markers = _floor_markers_from_text(items)
    area_items = [item for item in items if ROOM_AREA_PATTERN.search(item.text)]
    name_items = [item for item in items if _looks_like_room_name(item.text)]
    candidates: list[dict] = []
    seen: set[tuple[str, str, float, int, int]] = set()

    for area_item in area_items:
        match = ROOM_AREA_PATTERN.search(area_item.text)
        if not match:
            continue

        nearby_names = [
            item
            for item in name_items
            if item.page == area_item.page
            and abs(item.x - area_item.x) <= 4.0
            and 0.0 < item.y - area_item.y <= 18.0
        ]
        if not nearby_names:
            continue

        name_item = min(nearby_names, key=lambda item: item.y - area_item.y)
        if _is_excluded_room_name(name_item.text):
            continue

        floor = _floor_for_text_item(name_item, floor_markers)
        area = _to_float(match.group("area"))
        key = (floor, _normalized_name(name_item.text), round(area, 2), round(name_item.x), round(name_item.y))
        if key in seen:
            continue
        seen.add(key)

        height = 2.50
        candidates.append(
            {
                "id": _new_id("raum"),
                "floor": floor,
                "room_number": "",
                "name": name_item.text,
                "room_type": _room_type_from_name(name_item.text),
                "indoor_temperature_c": _room_temperature({"name": name_item.text}),
                "width_m": None,
                "length_m": None,
                "area_m2": _round(area),
                "height_m": height,
                "volume_m3": _round(area * height),
                "min_air_change_h": 0.5,
                "components": [],
                "source": "pdf_text",
            }
        )

    return candidates


def _auto_room_key(room: dict) -> tuple[str, str]:
    return (str(room.get("floor") or ""), _normalized_name(room.get("name")))


def _is_floor_placeholder(room: dict) -> bool:
    floor = _normalized_name(room.get("floor"))
    name = _normalized_name(room.get("name"))
    area = _to_float(room.get("area_m2"), 0.0)
    known_floor = floor in {_normalized_name(label) for label in FLOOR_LABELS.values()}
    return known_floor and name in {"", "raum"} and area <= 0.0


def _filter_auto_rooms(rooms: list[dict]) -> list[dict]:
    filtered = []
    for room in rooms:
        if not isinstance(room, dict):
            continue
        if _is_excluded_room_name(room.get("name")) or _is_floor_placeholder(room):
            continue
        filtered.append(room)
    return filtered


def _estimated_components_for_room(room: dict, building: dict) -> list[dict]:
    area = _to_float(room.get("area_m2"), 0.0)
    if area <= 0.0 or _is_excluded_room_name(room.get("name")):
        return []

    height = _to_float(room.get("height_m"), 2.50)
    perimeter = 4 * (area ** 0.5)
    room_type = _normalized_name(room.get("room_type") or room.get("name"))
    floor = _normalized_name(room.get("floor"))
    outside_share = 0.55
    if any(token in room_type for token in ["flur", "verkehr", "speis", "wc"]):
        outside_share = 0.35
    elif any(token in room_type for token in ["wohnen", "kind", "schlafen", "bad", "buero"]):
        outside_share = 0.65

    thermal_bridge = _to_float(building.get("thermal_bridge_u"), DEFAULT_BUILDING["thermal_bridge_u"])
    components = [
        {
            "id": _new_id("bauteil"),
            "orientation": "",
            "type": "AW",
            "label": "Außenwand Näherung aus Planfläche",
            "boundary": "outside",
            "area_m2": _round(perimeter * height * outside_share),
            "u_value": DEFAULT_U_VALUES["exterior_wall"],
            "thermal_bridge_u": thermal_bridge,
            "source": "estimated",
        }
    ]

    if "untergeschoss" in floor or "keller" in floor:
        components.append(
            {
                "id": _new_id("bauteil"),
                "orientation": "",
                "type": "BE",
                "label": "Boden gegen Erdreich Näherung",
                "boundary": "ground",
                "area_m2": _round(area),
                "u_value": DEFAULT_U_VALUES["ground"],
                "thermal_bridge_u": thermal_bridge,
                "source": "estimated",
            }
        )
    elif "obergeschoss" in floor or "dachgeschoss" in floor:
        components.append(
            {
                "id": _new_id("bauteil"),
                "orientation": "",
                "type": "DA",
                "label": "Dach/Decke Näherung",
                "boundary": "outside",
                "area_m2": _round(area),
                "u_value": DEFAULT_U_VALUES["roof"],
                "thermal_bridge_u": thermal_bridge,
                "source": "estimated",
            }
        )
    return components


def _merge_room_candidates(project: dict, extracted_payloads: list[dict], text_candidates: list[dict]) -> tuple[dict, list[str]]:
    merged, notes = _merge_extracted_payloads(project, extracted_payloads)
    extracted_rooms = _filter_auto_rooms(merged.get("rooms", []))
    candidates_by_key: dict[tuple[str, str], list[dict]] = {}
    for candidate in text_candidates:
        candidates_by_key.setdefault(_auto_room_key(candidate), []).append(deepcopy(candidate))

    used_candidate_ids: set[str] = set()
    final_rooms: list[dict] = []

    for room in extracted_rooms:
        key = _auto_room_key(room)
        available_candidates = [
            candidate for candidate in candidates_by_key.get(key, []) if str(candidate.get("id")) not in used_candidate_ids
        ]
        if available_candidates:
            baseline = min(
                available_candidates,
                key=lambda candidate: abs(_to_float(candidate.get("area_m2"), 0.0) - _to_float(room.get("area_m2"), 0.0)),
            )
            used_candidate_ids.add(str(baseline.get("id")))
            candidate_area = baseline.get("area_m2")
            candidate_volume = baseline.get("volume_m3")
            components = room.get("components") or baseline.get("components") or []
            baseline.update({key_name: value for key_name, value in room.items() if value not in (None, "", [])})
            baseline["area_m2"] = candidate_area or baseline.get("area_m2")
            baseline["volume_m3"] = candidate_volume or baseline.get("volume_m3")
            baseline["components"] = components
            final_rooms.append(baseline)
        elif _to_float(room.get("area_m2"), 0.0) > 0.0:
            final_rooms.append(room)

    for candidates in candidates_by_key.values():
        for candidate in candidates:
            if str(candidate.get("id")) not in used_candidate_ids:
                final_rooms.append(candidate)

    if final_rooms:
        building = merged.get("building") or {}
        estimated_count = 0
        rooms = []
        for room in final_rooms:
            if not room.get("components"):
                room["components"] = _estimated_components_for_room(room, building)
                if room["components"]:
                    estimated_count += 1
            rooms.append(room)
        merged["rooms"] = rooms
        if estimated_count:
            notes.append(
                f"Für {estimated_count} Raum/Räume ohne eindeutig erkannte Bauteile wurden prüfbare "
                "Näherungsbauteile aus Raumfläche und Geschoss erzeugt."
            )

    if text_candidates:
        notes.append(f"{len(text_candidates)} beheizte Raum/Räume wurden aus dem PDF-Textlayer übernommen.")
    return merged, notes


def _resize_vision_image(image: Image.Image, max_edge_px: int) -> Image.Image:
    prepared = image.convert("RGB")
    if max(prepared.size) > max_edge_px:
        prepared.thumbnail((max_edge_px, max_edge_px), Image.Resampling.LANCZOS)
    return prepared


def _jpeg_bytes(image: Image.Image, quality: int) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=quality, optimize=True)
    return buffer.getvalue()


def _pil_to_vision_image(image: Image.Image, label: str) -> VisionImage:
    max_edge = MAX_VISION_IMAGE_EDGE_PX
    last_image = _resize_vision_image(image, max_edge)
    last_bytes = _jpeg_bytes(last_image, VISION_IMAGE_JPEG_QUALITIES[-1])

    while max_edge >= MIN_VISION_IMAGE_EDGE_PX:
        prepared = _resize_vision_image(image, max_edge)
        for quality in VISION_IMAGE_JPEG_QUALITIES:
            encoded_bytes = _jpeg_bytes(prepared, quality)
            if len(encoded_bytes) <= MAX_VISION_IMAGE_BYTES:
                encoded = base64.b64encode(encoded_bytes).decode("ascii")
                return VisionImage(
                    label=label,
                    data_url=f"data:image/jpeg;base64,{encoded}",
                    byte_size=len(encoded_bytes),
                    width_px=prepared.width,
                    height_px=prepared.height,
                )
            last_image = prepared
            last_bytes = encoded_bytes
        max_edge = int(max_edge * 0.85)

    encoded = base64.b64encode(last_bytes).decode("ascii")
    return VisionImage(
        label=label,
        data_url=f"data:image/jpeg;base64,{encoded}",
        byte_size=len(last_bytes),
        width_px=last_image.width,
        height_px=last_image.height,
    )


def _file_to_vision_image(path: Path, label: str) -> VisionImage:
    try:
        with Image.open(path) as image:
            return _pil_to_vision_image(image, label)
    except OSError as exc:
        raise ValueError(f"{label}: Bilddatei konnte nicht gelesen werden.") from exc


def _pdf_render_scale(page) -> float:
    width, height = page.get_size()
    longest_edge = max(float(width), float(height), 1.0)
    return min(MAX_PDF_RENDER_SCALE, max(1.0, MAX_VISION_IMAGE_EDGE_PX / longest_edge))


def _render_pdf(path: Path, source_name: str) -> tuple[list[VisionImage], list[str]]:
    images: list[VisionImage] = []
    notes: list[str] = []
    try:
        pdf = pdfium.PdfDocument(str(path))
    except Exception as exc:
        raise ValueError(f"{source_name}: PDF konnte nicht gelesen oder gerendert werden.") from exc

    try:
        page_count = len(pdf)
        if page_count > MAX_VISION_PAGES:
            notes.append(
                f"{source_name}: {page_count - MAX_VISION_PAGES} Seite(n) wurden nicht automatisch analysiert "
                f"(Limit: {MAX_VISION_PAGES})."
            )

        for page_index in range(min(page_count, MAX_VISION_PAGES)):
            label = f"{source_name}, Seite {page_index + 1}"
            try:
                page = pdf[page_index]
                bitmap = page.render(scale=_pdf_render_scale(page))
                images.append(_pil_to_vision_image(bitmap.to_pil(), label))
            except Exception as exc:
                notes.append(f"{label}: Seite konnte nicht automatisch gerendert werden ({exc}).")
    finally:
        pdf.close()
    return images, notes


def _save_plan_uploads(username: str, project_id: str, uploads) -> tuple[list[dict], list[VisionImage], list[dict], list[str]]:
    settings = get_settings()
    target_dir = settings.data_dir / "heizlast" / username / project_id / "plans"
    target_dir.mkdir(parents=True, exist_ok=True)

    saved_files: list[dict] = []
    vision_images: list[VisionImage] = []
    text_candidates: list[dict] = []
    notes: list[str] = []
    for upload in uploads:
        original = Path(upload.filename or "").name
        safe_name = secure_filename(original)
        if not safe_name:
            continue

        target = target_dir / safe_name
        suffix = target.suffix.lower()
        if suffix not in {".pdf", ".png", ".jpg", ".jpeg", ".webp"}:
            continue

        upload.save(target)
        saved_files.append(
            {
                "file": safe_name,
                "relative_path": target.relative_to(settings.project_root).as_posix()
                if target.is_relative_to(settings.project_root)
                else str(target),
                "uploaded_at": _now(),
            }
        )

        try:
            if suffix == ".pdf":
                text_candidates.extend(_room_candidates_from_pdf_text(target))
                rendered_images, render_notes = _render_pdf(target, safe_name)
                vision_images.extend(rendered_images)
                notes.extend(render_notes)
            elif suffix in {".png", ".jpg", ".jpeg", ".webp"}:
                vision_images.append(_file_to_vision_image(target, safe_name))
        except ValueError as exc:
            notes.append(str(exc))

    return saved_files, vision_images, text_candidates, notes


def _extract_json_object(raw: str) -> dict:
    cleaned = (raw or "").strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`")
        cleaned = cleaned.removeprefix("json").strip()

    try:
        parsed = json.loads(cleaned)
        return parsed if isinstance(parsed, dict) else {}
    except json.JSONDecodeError:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start >= 0 and end > start:
            try:
                parsed = json.loads(cleaned[start : end + 1])
                return parsed if isinstance(parsed, dict) else {}
            except json.JSONDecodeError:
                return {}
    return {}


def _extracted_project_title(extracted: dict) -> str:
    title = str(extracted.get("title") or "").strip()
    if title:
        return title

    building = extracted.get("building")
    if isinstance(building, dict):
        return str(building.get("project_name") or "").strip()
    return ""


def _vision_batches(images: list[VisionImage]) -> list[list[VisionImage]]:
    batches: list[list[VisionImage]] = []
    current: list[VisionImage] = []
    current_bytes = 0

    for image in images:
        next_too_large = current_bytes + image.byte_size > MAX_VISION_BATCH_BYTES
        batch_full = len(current) >= MAX_VISION_BATCH_IMAGES
        if current and (next_too_large or batch_full):
            batches.append(current)
            current = []
            current_bytes = 0

        current.append(image)
        current_bytes += image.byte_size

    if current:
        batches.append(current)
    return batches


def _merge_extracted_payloads(project: dict, extracted_payloads: list[dict]) -> tuple[dict, list[str]]:
    merged = deepcopy(project)
    rooms: list[dict] = []
    notes: list[str] = []
    extracted_climate_values: dict[str, Any] = {}

    for extracted in extracted_payloads:
        title = _extracted_project_title(extracted)
        if title:
            merged["title"] = title

        building = extracted.get("building")
        if isinstance(building, dict):
            for key, value in building.items():
                if value in (None, ""):
                    continue
                if key in CLIMATE_CSV_MANAGED_FIELDS:
                    extracted_climate_values[key] = value
                else:
                    merged["building"][key] = value

        extracted_rooms = extracted.get("rooms")
        if isinstance(extracted_rooms, list):
            rooms.extend(room for room in extracted_rooms if isinstance(room, dict))

        extracted_notes = extracted.get("notes")
        if isinstance(extracted_notes, list):
            notes.extend(str(note) for note in extracted_notes if str(note or "").strip())

    if rooms:
        merged["rooms"] = rooms
    climate_entry = _apply_climate_data(merged, force=True)
    _apply_extracted_climate_fallbacks(merged["building"], climate_entry, extracted_climate_values)
    _apply_project_title_from_building(merged)
    return merged, notes


def _extraction_prompt(
    project: dict,
    image_labels: list[str] | None = None,
    text_candidates: list[dict] | None = None,
) -> str:
    context = "\n\n".join(
        part
        for part in [project.get("manual_context", ""), project.get("rag_context", "")]
        if str(part or "").strip()
    )
    images_context = "\n".join(f"{index + 1}. {label}" for index, label in enumerate(image_labels or []))
    candidate_context = json.dumps(
        [
            {
                "floor": candidate.get("floor"),
                "name": candidate.get("name"),
                "area_m2": candidate.get("area_m2"),
                "room_type": candidate.get("room_type"),
            }
            for candidate in (text_candidates or [])[:80]
        ],
        ensure_ascii=False,
    )
    return (
        "Du liest Baupläne für eine Heizlastberechnung nach DIN EN 12831 aus. "
        "Extrahiere alle sicher erkennbaren Werte und gib ausschließlich JSON zurück. "
        "Schätze keine Werte, wenn sie nicht im Plan oder Kontext stehen. "
        "Nutze Meter, Quadratmeter, Kubikmeter, Grad Celsius und W/(m2K). "
        "Fuelle, soweit sicher erkennbar, auch die Pflichtfelder der vereinfachten DIN/TS-12831-Heizlast: "
        "Gebaeudevolumen, Norm-Innentemperatur, Norm-Außentemperatur oder PLZ, Luftdichtheit, "
        "Raumtyp, Anzahl Außen-/Innenwaende, Grundflaeche, Raumhoehe, Boden-/Deckenangrenzung und Bauteilflaechen. "
        "Fuer PLZ-bezogene Klimadaten hat bwp_klimadaten.csv Vorrang; extrahiere dafuer vor allem die PLZ. "
        "Gib Klimadatenfelder wie Ort/Referenzort, Norm-Aussentemperatur, Jahresmittel, Heizperiodenmittel, "
        "Hoehe, Klimazone und Koordinaten nur aus, wenn sie ohne CSV-Treffer aus Plan oder Kontext hervorgehen. "
        "Bei M 1:100 gilt: 1 cm im Plan entspricht 1 m real. "
        "Wenn Raumflächen im Plan stehen, übernimm diese bevorzugt. "
        "Wenn nur Maßketten erkennbar sind, nutze sie zur Flächenermittlung. "
        "Erkenne jeden Raum einzeln. Erzeuge niemals nur Sammelräume wie Untergeschoss, Erdgeschoss oder Obergeschoss. "
        "Garage, Garagen, Zufahrt, Stellplätze, Terrasse und Balkon dürfen nicht als beheizte Räume ausgegeben werden. "
        "Erkenne Geschosse, Raumnamen, Raumflächen, Wand-/Fenster-/Türbauteile, Orientierungen und angrenzende Bereiche.\n\n"
        f"Bilder in dieser Anfrage:\n{images_context or 'Keine Bildlabels.'}\n\n"
        "Aus dem PDF-Textlayer bereits erkannte beheizte Raumkandidaten. "
        "Diese Liste ist verbindlich, sofern sie zum Bild passt; ergänze dazu Bauteile und fehlende Werte:\n"
        f"{candidate_context or '[]'}\n\n"
        "JSON-Schema:\n"
        "{\n"
        "  \"title\": string,\n"
        "  \"building\": {\"project_name\": string, \"project_number\": string, \"customer\": string, "
        "\"contact_person\": string, \"address\": string, \"postal_code\": string, \"city\": string, "
        "\"calculation_date\": string, \"building_length_m\": number, \"building_width_m\": number, "
        "\"building_height_m\": number, \"number_of_storeys\": number, \"gross_floor_area_m2\": number, "
        "\"envelope_area_m2\": number, \"external_volume_m3\": number, \"internal_volume_m3\": number, "
        "\"design_inside_temperature_c\": number, \"outside_temperature_c\": number, "
        "\"annual_mean_temperature_c\": number, \"thermal_bridge_u\": number, \"ventilation_enabled\": boolean, "
        "\"air_tightness\": 1|2|3, \"construction_type\": \"massive|timber\", "
        "\"age_class\": 1|2|3|4|5|6|7|8, \"ground_depth_m\": number, "
        "\"groundwater_depth_m\": number, \"ground_perimeter_m\": number},\n"
        "  \"rooms\": [{\"floor\": string, \"room_number\": string, \"name\": string, "
        "\"room_type\": string, \"api_room_type\": 1|2|3|4|5, \"construction_type\": \"massive|timber\", "
        "\"age_class\": 1|2|3|4|5|6|7|8, \"number_of_exterior_walls\": number, "
        "\"number_of_interior_walls\": number, \"floor_adjacency\": \"unheated|heated|ground\", "
        "\"ceiling_adjacency\": \"unheated|heated|outside\", \"indoor_temperature_c\": number, \"width_m\": number, "
        "\"length_m\": number, \"area_m2\": number, \"height_m\": number, "
        "\"volume_m3\": number, \"min_air_change_h\": number, \"components\": ["
        "{\"orientation\": string, \"type\": \"AW|AF|AT|DA|DE|FB|BE|IW|IT\", "
        "\"width_m\": number, \"height_m\": number, \"gross_area_m2\": number, "
        "\"deduction_area_m2\": number, \"area_m2\": number, "
        "\"area_mode\": \"direct|exterior_walls|interior_walls|windows\", "
        "\"predefined_thermal_transmittance_id\": number, \"additional_insulation_cm\": number, "
        "\"boundary\": \"outside|unheated|heated|ground\", "
        "\"adjacent_temperature_c\": number, \"u_value\": number, "
        "\"thermal_bridge_u\": number, \"correction_factor\": number}]}],\n"
        "  \"notes\": [string]\n"
        "}\n\n"
        f"Zusätzlicher Kontext:\n{context or 'Kein Zusatzkontext.'}"
    )


def _analyze_vision_batch(
    client: MammouthClient,
    project: dict,
    batch: list[VisionImage],
    text_candidates: list[dict],
    model_name: str | None,
) -> tuple[str, dict]:
    prompt = _extraction_prompt(project, [image.label for image in batch], text_candidates)
    raw = client.complete_with_images(prompt, [image.data_url for image in batch], model=model_name, max_tokens=5000)
    return raw, _extract_json_object(raw)


def _fallback_heatload_model(current_model: str) -> str:
    settings = get_settings()
    for model_id in (settings.mammouth_vision_model, "gpt-4o"):
        candidate = str(model_id or "").strip()
        if candidate and candidate != current_model:
            return candidate
    return ""


def analyze_plan(username: str, project_id: str, uploads, selected_model: str | None = None) -> dict:
    project = get_project(username, project_id)
    model_name = resolve_heatload_model_id(selected_model or project.get("selected_model"))
    saved_files, vision_images, text_candidates, processing_notes = _save_plan_uploads(username, project_id, uploads)
    if not vision_images:
        if text_candidates:
            merged, extraction_notes = _merge_room_candidates(project, [{}], text_candidates)
            merged["plan_files"] = list(project.get("plan_files", [])) + saved_files
            merged["selected_model"] = model_name
            merged["extraction"] = {
                "status": "extracted",
                "raw_text": "",
                "notes": processing_notes
                + [
                    "Die Bildanalyse konnte nicht gestartet werden; erkannte Räume aus dem PDF-Textlayer wurden übernommen."
                ]
                + extraction_notes,
                "updated_at": _now(),
            }
            return _replace_project(username, _normalize_project(merged))
        if processing_notes:
            raise ValueError("Keine auswertbaren PDF- oder Bilddateien hochgeladen. " + " ".join(processing_notes))
        raise ValueError("Keine auswertbaren PDF- oder Bilddateien hochgeladen.")

    client = MammouthClient()
    raw_chunks: list[str] = []
    extracted_payloads: list[dict] = []
    analysis_notes = list(processing_notes)
    active_model = model_name
    used_fallback_model = False

    for batch_index, batch in enumerate(_vision_batches(vision_images), start=1):
        labels = ", ".join(image.label for image in batch)
        try:
            raw, extracted = _analyze_vision_batch(client, project, batch, text_candidates, active_model)
        except MammouthAPIError as exc:
            if exc.status_code == 413:
                raise RuntimeError(
                    "Der Bauplan ist trotz automatischer Komprimierung noch zu groß für die Mammouth API. "
                    f"Betroffene Seite(n): {labels}."
                ) from exc
            fallback_model = _fallback_heatload_model(active_model)
            if exc.transient and not used_fallback_model and fallback_model:
                analysis_notes.append(
                    f"Das Abfragemodell {active_model} war vorübergehend nicht erreichbar "
                    f"({exc.status_code}); die Analyse wurde mit {fallback_model} fortgesetzt."
                )
                try:
                    raw, extracted = _analyze_vision_batch(client, project, batch, text_candidates, fallback_model)
                except MammouthAPIError as fallback_exc:
                    if fallback_exc.status_code == 413:
                        raise RuntimeError(
                            "Der Bauplan ist trotz automatischer Komprimierung noch zu groß für die Mammouth API. "
                            f"Betroffene Seite(n): {labels}."
                        ) from fallback_exc
                    raise
                active_model = fallback_model
                used_fallback_model = True
            else:
                raise
        except RuntimeError as exc:
            if "413" in str(exc):
                raise RuntimeError(
                    "Der Bauplan ist trotz automatischer Komprimierung noch zu groß für die Mammouth API. "
                    f"Betroffene Seite(n): {labels}."
                ) from exc
            raise

        raw_chunks.append(f"Batch {batch_index}: {raw}")
        if extracted:
            extracted_payloads.append(extracted)
        else:
            labels = ", ".join(image.label for image in batch)
            analysis_notes.append(f"Keine verwertbare JSON-Struktur für {labels} erkannt.")

    if not extracted_payloads and text_candidates:
        extracted_payloads = [{}]
        analysis_notes.append("Die Vision-Antwort enthielt keine verwertbare JSON-Struktur; PDF-Textlayer wurde als Fallback genutzt.")

    if not extracted_payloads:
        raise RuntimeError("Die Bilderkennung hat keine verwertbare JSON-Struktur geliefert.")

    merged, extraction_notes = _merge_room_candidates(project, extracted_payloads, text_candidates)
    merged["plan_files"] = list(project.get("plan_files", [])) + saved_files
    merged["selected_model"] = active_model
    merged["extraction"] = {
        "status": "extracted",
        "raw_text": "\n\n---\n\n".join(raw_chunks),
        "notes": analysis_notes + extraction_notes,
        "updated_at": _now(),
    }
    return _replace_project(username, _normalize_project(merged))


def attach_rag_context(username: str, project_id: str, query: str) -> dict:
    project = get_project(username, project_id)
    query = (query or "").strip()
    if not query:
        project["rag_context"] = ""
        return _replace_project(username, project)

    payload = json.loads(str(hybrid_search.invoke({"query": query})))
    context_items = payload.get("context") if isinstance(payload, dict) else []
    lines = []
    for item in context_items or []:
        if not isinstance(item, dict):
            continue
        title = item.get("document_title") or "RAG-Quelle"
        excerpt = item.get("excerpt") or ""
        lines.append(f"{title}: {excerpt}")

    project["rag_context"] = "\n\n".join(lines) or "Keine passenden RAG-Quellen gefunden."
    return _replace_project(username, project)
