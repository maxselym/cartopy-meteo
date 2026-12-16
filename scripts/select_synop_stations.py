from __future__ import annotations

import csv
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "synop"
SOURCE_FILE = DATA_DIR / "stations.csv"
OUTPUT_FILE = DATA_DIR / "stations_selected.csv"

# Map extent from main.py.
LAT_MIN, LAT_MAX = 40.0, 85.0
LON_MIN, LON_MAX = -45.0, 60.0

# One station per occupied 10° latitude x 15° longitude cell.
LAT_STEP = 2.0
LON_STEP = 4.0
STATIONS_PER_CELL = 1


def normalize_wmo(value: str) -> str:
    value = (value or "").strip()
    if not value:
        return ""
    try:
        number = float(value)
        if number.is_integer():
            value = str(int(number))
    except ValueError:
        pass
    if value.isdigit() and len(value) <= 5:
        return value.zfill(5)
    return ""


def select_stations() -> list[dict[str, str]]:
    if not SOURCE_FILE.exists():
        raise FileNotFoundError(f"Не найден каталог OSCAR: {SOURCE_FILE}")

    with SOURCE_FILE.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        required = {"wmo_id", "name", "latitude", "longitude", "station_type", "status"}
        missing = required - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"В stations.csv отсутствуют колонки: {sorted(missing)}")
        rows = list(reader)

    candidates: list[dict] = []
    for row in rows:
        wmo = normalize_wmo(row.get("wmo_id", ""))
        if not wmo:
            continue

        # Use active fixed land stations; historical synop_seen is ignored.
        if (row.get("status") or "").strip().casefold() != "operational":
            continue
        if (row.get("station_type") or "").strip().casefold() != "land (fixed)":
            continue

        try:
            lat = float(row["latitude"])
            lon = float(row["longitude"])
        except (TypeError, ValueError):
            continue

        if not (LAT_MIN <= lat <= LAT_MAX and LON_MIN <= lon <= LON_MAX):
            continue

        lat_bin = LAT_MIN + math.floor((lat - LAT_MIN) / LAT_STEP) * LAT_STEP
        lon_bin = LON_MIN + math.floor((lon - LON_MIN) / LON_STEP) * LON_STEP
        lat_center = lat_bin + LAT_STEP / 2
        lon_center = lon_bin + LON_STEP / 2

        # Approximate local distance to cell centre; scale longitude by cos(latitude).
        distance = math.sqrt(
            (lat - lat_center) ** 2
            + ((lon - lon_center) * math.cos(math.radians(lat_center))) ** 2
        )

        selected = dict(row)
        selected["wmo_id"] = wmo
        selected["grid_lat_min"] = f"{lat_bin:g}"
        selected["grid_lon_min"] = f"{lon_bin:g}"
        selected["grid_candidates"] = ""
        selected["_distance"] = distance
        candidates.append(selected)

    # Pick exactly one station nearest the centre of each occupied grid cell.
    by_cell: dict[tuple[str, str], list[dict]] = {}
    for row in candidates:
        key = (row["grid_lat_min"], row["grid_lon_min"])
        by_cell.setdefault(key, []).append(row)

    selected_rows = []

    for key in sorted(by_cell, key=lambda x: (float(x[0]), float(x[1]))):
        group = sorted(by_cell[key], key=lambda r: r["_distance"])

        for rank, station in enumerate(group[:STATIONS_PER_CELL], start=1):
            station["grid_candidates"] = str(len(group))
            station["grid_rank"] = str(rank)
            station.pop("_distance", None)
            selected_rows.append(station)

    if not selected_rows:
        raise RuntimeError("После фильтрации не осталось станций для выборки")

    # Deterministic output order, with WMO IDs kept as strings (leading zero preserved).
    return selected_rows


def main() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    selected = select_stations()

    extra_fields = ["grid_lat_min", "grid_lon_min", "grid_candidates"]
    fieldnames = list(selected[0].keys())
    for field in extra_fields:
        if field not in fieldnames:
            fieldnames.append(field)

    with OUTPUT_FILE.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(selected)

    print("Кандидатов после фильтрации: operational + Land (fixed)")
    print(f"Выбрано станций: {len(selected)}")
    print(f"Сетка: {LAT_STEP:g}° широты x {LON_STEP:g}° долготы")
    print(f"Файл: {OUTPUT_FILE}")
    for row in selected:
        print(
            f"{row['wmo_id']}  {row.get('name', ''):<30} "
            f"{row['latitude']}, {row['longitude']} "
            f"cell=({row['grid_lat_min']}, {row['grid_lon_min']})"
        )


if __name__ == "__main__":
    main()
