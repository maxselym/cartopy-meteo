from __future__ import annotations

import csv
import json
import logging
import re
import ssl
import time
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import certifi

# --------------------------------------------------
# Configuration
# --------------------------------------------------

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "synop"

RAW_JSON = DATA_DIR / "oscar_stations_raw.json"
CATALOG_CSV = DATA_DIR / "stations.csv"
UNMATCHED_CSV = DATA_DIR / "stations_unmatched.csv"

SYNOP_FILES = [
    ROOT / "synop" / "synop_26.csv",
    ROOT / "synop" / "synop_27.csv",
]

API_URL = "https://oscar.wmo.int/surface/rest/api/search/station"

BOUNDS = {
    "latitudeMin": 40,
    "latitudeMax": 82,
    "longitudeMin": -45,
    "longitudeMax": 60,
}

PAGE_SIZE = 50000
TIMEOUT = 30

HEADERS = {"User-Agent": "MeteorologicalMap/1.0"}
SSL_CONTEXT = ssl.create_default_context(cafile=certifi.where())
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)


# --------------------------------------------------
# OSCAR API
# --------------------------------------------------


def fetch_page(page: int) -> dict:
    params = {
        **BOUNDS,
        "page": page,
        "items": PAGE_SIZE,
    }

    url = f"{API_URL}?{urlencode(params)}"

    request = Request(url, headers=HEADERS)

    with urlopen(request, timeout=TIMEOUT, context=SSL_CONTEXT) as response:
        if response.status != 200:
            raise RuntimeError(f"OSCAR HTTP {response.status}")

        return json.loads(response.read().decode("utf-8"))


def fetch_all_stations() -> list[dict]:
    result = []
    page = 1

    while True:
        logging.info("OSCAR: загрузка страницы %s", page)

        data = fetch_page(page)

        if "stationSearchResults" not in data:
            raise RuntimeError(
                f"Неожиданная структура ответа OSCAR. Ключи: {list(data.keys())}"
            )

        stations = data["stationSearchResults"]

        if not isinstance(stations, list):
            raise RuntimeError("stationSearchResults не является списком")

        result.extend(stations)

        page_count = int(data.get("pageCount", 1))

        logging.info(
            "Получено %s станций, всего %s",
            len(stations),
            len(result),
        )

        if page >= page_count or not stations:
            break

        page += 1
        time.sleep(0.5)

    return result


# --------------------------------------------------
# WMO identification
# --------------------------------------------------

WMO_WIGOS_PATTERN = re.compile(r"^0-20000-0-(\d{5})$")


def get_wigos_ids(station: dict) -> list[str]:
    identifiers = station.get("wigosStationIdentifiers", [])

    result = []

    for item in identifiers:
        if isinstance(item, dict):
            value = item.get("wigosStationIdentifier")
            if value:
                result.append(str(value))

    primary = station.get("wigosId")

    if primary:
        result.insert(0, str(primary))

    return list(dict.fromkeys(result))


def extract_wmo_id(station: dict) -> str:
    identifiers = get_wigos_ids(station)

    # Сначала проверяем primary WIGOS ID
    for identifier in identifiers:
        match = WMO_WIGOS_PATTERN.fullmatch(identifier)

        if match:
            return match.group(1)

    return ""


# --------------------------------------------------
# SYNOP reports
# --------------------------------------------------


def load_synop_ids() -> set[str]:
    result = set()

    for path in SYNOP_FILES:
        if not path.exists():
            logging.warning("SYNOP-файл не найден: %s", path)
            continue

        with path.open("r", encoding="utf-8-sig", newline="") as file:
            reader = csv.DictReader(file)

            for row in reader:
                wmo = row.get("WMO_ID", "").strip()

                if re.fullmatch(r"\d{5}", wmo):
                    result.add(wmo)

    logging.info("Уникальных WMO ID в SYNOP: %s", len(result))

    return result


# --------------------------------------------------
# Normalization
# --------------------------------------------------

FIELDS = [
    "wmo_id",
    "wigos_id",
    "name",
    "country",
    "latitude",
    "longitude",
    "elevation",
    "station_type",
    "station_class",
    "status",
    "oscar_id",
    "synop_seen",
]


def normalize_station(
    station: dict,
    synop_ids: set[str],
) -> dict:

    identifiers = get_wigos_ids(station)

    primary_wigos = next(
        (
            item["wigosStationIdentifier"]
            for item in station.get("wigosStationIdentifiers", [])
            if isinstance(item, dict)
            and item.get("primary")
            and item.get("wigosStationIdentifier")
        ),
        station.get("wigosId", ""),
    )

    wmo_id = extract_wmo_id(station)

    return {
        "wmo_id": wmo_id,
        "wigos_id": primary_wigos or "",
        "name": station.get("name", ""),
        "country": station.get("territory", ""),
        "latitude": station.get("latitude", ""),
        "longitude": station.get("longitude", ""),
        "elevation": station.get("elevation", ""),
        "station_type": station.get("stationTypeName", ""),
        "station_class": "",
        "status": station.get("declaredStatus", ""),
        "oscar_id": station.get("id", ""),
        "synop_seen": ("yes" if wmo_id in synop_ids else "no"),
    }


# --------------------------------------------------
# CSV output
# --------------------------------------------------


def save_csv(path: Path, rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(
            file,
            fieldnames=FIELDS,
        )

        writer.writeheader()
        writer.writerows(rows)


def main():
    DATA_DIR.mkdir(parents=True, exist_ok=True)

    # 1. Download
    stations = fetch_all_stations()

    # 2. Save original API response
    RAW_JSON.write_text(
        json.dumps(
            stations,
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    # 3. Load received SYNOP identifiers
    synop_ids = load_synop_ids()

    # 4. Normalize
    rows = [normalize_station(station, synop_ids) for station in stations]

    # 5. Full catalogue
    save_csv(CATALOG_CSV, rows)

    # 6. SYNOP stations missing in OSCAR
    known_wmo = {row["wmo_id"] for row in rows if row["wmo_id"]}

    unmatched = [
        {
            "wmo_id": wmo,
            "source": "OGIMET",
        }
        for wmo in sorted(synop_ids - known_wmo)
    ]

    with UNMATCHED_CSV.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(
            file,
            fieldnames=["wmo_id", "source"],
        )
        writer.writeheader()
        writer.writerows(unmatched)

    # 7. Statistics
    with_wmo = [row for row in rows if row["wmo_id"]]

    seen = [row for row in rows if row["synop_seen"] == "yes"]

    logging.info("=" * 50)
    logging.info("OSCAR: %s станций", len(rows))
    logging.info("С WMO ID: %s", len(with_wmo))
    logging.info("Есть SYNOP: %s", len(seen))
    logging.info("Не сопоставлено: %s", len(unmatched))
    logging.info("Каталог: %s", CATALOG_CSV)
    logging.info("Исходный JSON: %s", RAW_JSON)
    logging.info("=" * 50)


if __name__ == "__main__":
    main()
