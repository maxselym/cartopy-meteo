from __future__ import annotations

import argparse
import csv
import io
import json
import logging
import math
import os
import re
import ssl
import sys
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

# Allow both "python -m download.manager" and direct execution.
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from config import (  # noqa: E402
    DOWNLOAD_RETRIES,
    DOWNLOAD_TIMEOUT,
    GFS_CYCLE,
    GFS_FILE,
    GFS_FORECAST_HOUR,
    METEO_DATE,
    OGIMET_OVERLOAD_WAIT,
    OGIMET_TIMEOUT,
    SYNOP_BEGIN,
    SYNOP_DELAY,
    SYNOP_END,
    SYNOP_FAILED_FILE,
    SYNOP_OUTPUT_FILE,
    SYNOP_STATIONS_FILE,
    SYNOP_BLOCKS,
)

try:
    import certifi
except ImportError:
    certifi = None


LOGGER = logging.getLogger("meteo_download")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")


class MeteoDataManager:
    """Единая точка управления загрузкой GFS и SYNOP, а также каталогом станций."""

    NOMADS_FILTER_URL = "https://nomads.ncep.noaa.gov/cgi-bin/filter_gfs_0p25.pl"
    NOMADS_ROOT = "https://nomads.ncep.noaa.gov/pub/data/nccf/com/gfs/prod"
    OSCAR_API_URL = "https://oscar.wmo.int/surface/rest/api/search/station"
    OGIMET_URL = "http://www.ogimet.com/cgi-bin/getsynop"

    # Область исходного каталога OSCAR и область итоговой синоптической карты.
    OSCAR_BOUNDS = {
        "latitudeMin": 40,
        "latitudeMax": 82,
        "longitudeMin": -45,
        "longitudeMax": 60,
    }
    MAP_BOUNDS = (40.0, 85.0, -45.0, 60.0)
    GRID_LAT_STEP = 2.0
    GRID_LON_STEP = 4.0
    STATIONS_PER_CELL = 1

    OSCAR_PAGE_SIZE = 50000
    OSCAR_TIMEOUT = 30
    OGIMET_MAX_ATTEMPTS = 2
    WMO_WIGOS_PATTERN = re.compile(r"^0-20000-0-(\d{5})$")

    SYNOP_FILES = tuple(ROOT / "synop" / f"synop_{block}.csv" for block in SYNOP_BLOCKS)
    SYNOP_ARCHIVE_FIELDS = ["WMO_ID", "HORA", "PARTE"]
    RAW_OSCAR_FILE = ROOT / "synop" / "oscar_stations_raw.json"
    STATION_CATALOG_FILE = ROOT / "synop" / "stations.csv"
    UNMATCHED_STATIONS_FILE = ROOT / "synop" / "stations_unmatched.csv"
    SELECTED_STATIONS_FILE = ROOT / "synop" / "stations_selected.csv"

    CATALOG_FIELDS = [
        "wmo_id", "wigos_id", "name", "country", "latitude", "longitude",
        "elevation", "station_type", "station_class", "status", "oscar_id",
        "synop_seen",
    ]
    SYNOP_FIELDS = ["WMO_ID", "ANO", "MES", "DIA", "HORA", "MINUTO", "PARTE"]
    SYNOP_ALIASES = {
        "WMO_ID": {"WMO_ID", "WMOIND", "STATION", "ESTACION"},
        "ANO": {"ANO", "YEAR"},
        "MES": {"MES", "MONTH"},
        "DIA": {"DIA", "DAY"},
        "HORA": {"HORA", "HOUR"},
        "MINUTO": {"MINUTO", "MIN", "MINUTE"},
        "PARTE": {"PARTE", "REPORT", "SYNOP"},
    }

    def __init__(self, synop_delay: float = SYNOP_DELAY):
        self.synop_delay = max(0.0, synop_delay)
        self.synop_dir = ROOT / "synop"
        self.synop_dir.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------
    # GFS cycle selection and .env update
    # ------------------------------------------------------------------

    @staticmethod
    def _gfs_cycle_url(cycle_time: datetime) -> str:
        date = cycle_time.strftime("%Y%m%d")
        cycle = cycle_time.strftime("%H")
        filename = f"gfs.t{cycle}z.pgrb2.0p25.f000"
        return f"{MeteoDataManager.NOMADS_ROOT}/gfs.{date}/{cycle}/atmos/{filename}"

    @staticmethod
    def _gfs_cycle_available(url: str, timeout: int) -> bool:
        headers = {"User-Agent": "CartopyMeteo/1.0"}
        try:
            request = Request(url, headers=headers, method="HEAD")
            with urlopen(request, timeout=timeout) as response:
                if response.status == 200:
                    return True
        except (HTTPError, URLError, TimeoutError, OSError):
            pass

        headers["Range"] = "bytes=0-15"
        try:
            request = Request(url, headers=headers)
            with urlopen(request, timeout=timeout) as response:
                prefix = response.read(16)
                return response.status in (200, 206) and prefix.startswith(b"GRIB")
        except (HTTPError, URLError, TimeoutError, OSError):
            return False

    def update_environment(
        self, synop_hours: int = 6, timeout: int = 15, lookback_days: int = 2
    ) -> dict[str, str]:
        if not 1 <= synop_hours <= 24:
            raise ValueError("Длина интервала SYNOP должна быть в диапазоне 1..24 ч")
        if timeout <= 0 or lookback_days < 0:
            raise ValueError("Тайм-аут должен быть положительным, lookback_days неотрицательным")

        now = datetime.now(UTC)
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
        candidates = [
            midnight - timedelta(days=day_offset) + timedelta(hours=hour)
            for day_offset in range(lookback_days + 1)
            for hour in (18, 12, 6, 0)
        ]
        cycle = None
        for candidate in sorted((item for item in candidates if item <= now), reverse=True):
            url = self._gfs_cycle_url(candidate)
            LOGGER.info("Проверка GFS %s UTC: %s", candidate.strftime("%Y-%m-%d %H"), url)
            if self._gfs_cycle_available(url, timeout):
                cycle = candidate
                break
        if cycle is None:
            raise RuntimeError(f"Не найден доступный цикл GFS за последние {lookback_days + 1} суток")

        synop_end = (now - timedelta(hours=1)).replace(minute=0, second=0, microsecond=0)
        synop_begin = synop_end - timedelta(hours=synop_hours)
        values = {
            "METEO_DATE": cycle.strftime("%Y%m%d"),
            "GFS_CYCLE": cycle.strftime("%H"),
            "GFS_FORECAST_HOUR": "000",
            "SYNOP_BEGIN": synop_begin.strftime("%Y%m%d%H%M"),
            "SYNOP_END": synop_end.strftime("%Y%m%d%H%M"),
            "GFS_OUTPUT_DIR": "download/data",
        }

        env_file = ROOT / ".env"
        if env_file.exists():
            lines = env_file.read_text(encoding="utf-8-sig").splitlines()
        else:
            example = ROOT / ".env.example"
            lines = example.read_text(encoding="utf-8-sig").splitlines() if example.exists() else []

        keys = set(values)
        written: set[str] = set()
        output = []
        for line in lines:
            match = re.match(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=", line)
            if match and match.group(1) in keys:
                key = match.group(1)
                if key not in written:
                    output.append(f"{key}={values[key]}")
                    written.add(key)
            else:
                output.append(line)
        output.extend(f"{key}={value}" for key, value in values.items() if key not in written)

        temporary = env_file.with_suffix(".env.tmp")
        temporary.write_text("\n".join(output).rstrip() + "\n", encoding="utf-8")
        temporary.replace(env_file)
        LOGGER.info(".env обновлён: цикл GFS %s, SYNOP %s — %s UTC",
                    cycle.strftime("%Y-%m-%d %H"), synop_begin, synop_end)
        return values

    # ------------------------------------------------------------------
    # GFS GRIB2
    # ------------------------------------------------------------------

    def build_gfs_url(self) -> str:
        params = {
            "file": GFS_FILE.name,
            "var_PRMSL": "on", "var_TMP": "on", "var_DPT": "on",
            "var_RH": "on", "var_UGRD": "on", "var_VGRD": "on",
            "var_VIS": "on", "var_GUST": "on",
            "lev_mean_sea_level": "on", "lev_2_m_above_ground": "on",
            "lev_10_m_above_ground": "on", "lev_surface": "on",
            "subregion": "", "toplat": "90", "bottomlat": "-90",
            "leftlon": "0", "rightlon": "359.75",
            "dir": f"/gfs.{METEO_DATE}/{GFS_CYCLE}/atmos",
        }
        return f"{self.NOMADS_FILTER_URL}?{urlencode(params)}"

    def download_gfs(self) -> None:
        url = self.build_gfs_url()
        GFS_FILE.parent.mkdir(parents=True, exist_ok=True)
        if GFS_FILE.is_file() and GFS_FILE.stat().st_size > 0:
            LOGGER.info("GFS уже существует: %s (%d байт)", GFS_FILE, GFS_FILE.stat().st_size)
            return

        temporary = GFS_FILE.with_name(GFS_FILE.name + ".part")
        headers = {
            "User-Agent": "CartopyMeteo/1.0",
            "Accept": "*/*",
            "Accept-Encoding": "identity",
        }
        last_error = None
        for attempt in range(1, DOWNLOAD_RETRIES + 1):
            try:
                LOGGER.info("Загрузка GFS %s, цикл %s UTC, f%s", METEO_DATE, GFS_CYCLE, GFS_FORECAST_HOUR)
                request = Request(url, headers=headers)
                with urlopen(request, timeout=DOWNLOAD_TIMEOUT) as response:
                    if getattr(response, "status", 200) != 200:
                        raise RuntimeError(f"HTTP {response.status}")
                    content_length = response.headers.get("Content-Length")
                    expected = int(content_length) if content_length and content_length.isdigit() else None
                    downloaded = 0
                    with temporary.open("wb") as output:
                        while chunk := response.read(1024 * 1024):
                            output.write(chunk)
                            downloaded += len(chunk)

                if downloaded == 0:
                    raise RuntimeError("Сервер вернул пустой файл")
                if expected is not None and downloaded != expected:
                    raise RuntimeError(f"Получено {downloaded} байт, ожидалось {expected}")
                with temporary.open("rb") as stream:
                    signature = stream.read(16)
                if len(signature) < 8 or signature[:4] != b"GRIB" or signature[7] != 2:
                    raise RuntimeError("Ответ не распознан как GRIB2; проверьте дату, цикл и срок прогноза")
                os.replace(temporary, GFS_FILE)
                LOGGER.info("GFS сохранён: %s (%d байт)", GFS_FILE, downloaded)
                return
            except (HTTPError, URLError, TimeoutError, OSError, ValueError, RuntimeError) as exc:
                last_error = exc
                if temporary.exists():
                    temporary.unlink()
                LOGGER.warning("Попытка GFS %d/%d: %s", attempt, DOWNLOAD_RETRIES, exc)
                if attempt < DOWNLOAD_RETRIES:
                    time.sleep(10 * attempt)
        raise RuntimeError(f"Не удалось загрузить GFS: {last_error}") from last_error

    # ------------------------------------------------------------------
    # OSCAR station catalogue
    # ------------------------------------------------------------------

    def _fetch_oscar_page(self, page: int) -> dict:
        params = {**self.OSCAR_BOUNDS, "page": page, "items": self.OSCAR_PAGE_SIZE}
        url = f"{self.OSCAR_API_URL}?{urlencode(params)}"
        request = Request(url, headers={"User-Agent": "MeteorologicalMap/1.0"})
        context = ssl.create_default_context(cafile=certifi.where()) if certifi else None
        with urlopen(request, timeout=self.OSCAR_TIMEOUT, context=context) as response:
            if response.status != 200:
                raise RuntimeError(f"OSCAR HTTP {response.status}")
            return json.loads(response.read().decode("utf-8"))

    def fetch_oscar_stations(self) -> list[dict]:
        result = []
        page = 1
        while True:
            LOGGER.info("OSCAR: загрузка страницы %s", page)
            data = self._fetch_oscar_page(page)
            stations = data.get("stationSearchResults")
            if not isinstance(stations, list):
                raise RuntimeError(f"Неожиданная структура ответа OSCAR: {list(data)}")
            result.extend(stations)
            page_count = int(data.get("pageCount", 1))
            LOGGER.info("Получено %d станций, всего %d", len(stations), len(result))
            if page >= page_count or not stations:
                break
            page += 1
            time.sleep(0.5)
        return result

    @classmethod
    def _wigos_ids(cls, station: dict) -> list[str]:
        identifiers = station.get("wigosStationIdentifiers", [])
        result = [
            str(item["wigosStationIdentifier"])
            for item in identifiers
            if isinstance(item, dict) and item.get("wigosStationIdentifier")
        ]
        if station.get("wigosId"):
            result.insert(0, str(station["wigosId"]))
        return list(dict.fromkeys(result))

    @classmethod
    def _extract_wmo_id(cls, station: dict) -> str:
        for identifier in cls._wigos_ids(station):
            match = cls.WMO_WIGOS_PATTERN.fullmatch(identifier)
            if match:
                return match.group(1)
        return ""

    def download_synop_block_archives(self) -> None:
        """Скачивает обзорные SYNOP по WMO-блокам для обогащения каталога OSCAR."""
        headers = {
            "User-Agent": "Mozilla/5.0 (compatible; CartopyMeteo/1.0)",
            "Accept": "text/plain,text/csv,*/*",
        }

        for index, block in enumerate(SYNOP_BLOCKS):
            output_file = ROOT / "synop" / f"synop_{block}.csv"
            params = {
                "block": block,
                "begin": SYNOP_BEGIN,
                "end": SYNOP_END,
                "header": "yes",
            }
            url = f"{self.OGIMET_URL}?{urlencode(params)}"
            last_error = None

            for attempt in range(1, self.OGIMET_MAX_ATTEMPTS + 1):
                try:
                    request = Request(url, headers=headers)
                    with urlopen(request, timeout=OGIMET_TIMEOUT) as response:
                        body = response.read().decode("utf-8-sig", errors="replace")

                    if "Status: 501" in body or "Sorry, you are overstressing" in body:
                        raise RuntimeError("OGIMET перегружен (501)")

                    reports = []
                    for fields in csv.reader(io.StringIO(body)):
                        if len(fields) < 7:
                            continue
                        wmo = fields[0].strip()
                        if not re.fullmatch(r"\\d{5}", wmo) or not wmo.startswith(block):
                            continue

                        year, month, day, hour, minute = (
                            item.strip() for item in fields[1:6]
                        )
                        if not all(item.isdigit() for item in (year, month, day, hour, minute)):
                            continue
                        timestamp = (
                            f"{year.zfill(4)}{month.zfill(2)}{day.zfill(2)}"
                            f"{hour.zfill(2)}{minute.zfill(2)}"
                        )
                        reports.append({
                            "WMO_ID": wmo,
                            "HORA": timestamp,
                            "PARTE": fields[6].strip(),
                        })

                    # Сохраняем даже пустой результат с заголовком: это отличает
                    # успешно выполненный запрос без сообщений от отсутствующего файла.
                    self._write_csv(output_file, self.SYNOP_ARCHIVE_FIELDS, reports)
                    LOGGER.info(
                        "OGIMET блок %s: сообщений %d, станций %d; файл: %s",
                        block, len(reports),
                        len({row["WMO_ID"] for row in reports}), output_file,
                    )
                    break

                except (HTTPError, URLError, TimeoutError, OSError, RuntimeError) as exc:
                    last_error = exc
                    LOGGER.warning(
                        "OGIMET блок %s, попытка %d/%d: %s",
                        block, attempt, self.OGIMET_MAX_ATTEMPTS, exc,
                    )
                    if attempt < self.OGIMET_MAX_ATTEMPTS:
                        wait = OGIMET_OVERLOAD_WAIT if "501" in str(exc) else 15 * attempt
                        time.sleep(wait)
            else:
                raise RuntimeError(
                    f"Не удалось получить SYNOP архив для WMO-блока {block}: {last_error}"
                ) from last_error

            if index < len(SYNOP_BLOCKS) - 1:
                time.sleep(self.synop_delay)

    def _load_previous_synop_ids(self) -> set[str]:
        result = set()
        for path in self.SYNOP_FILES:
            if not path.exists():
                LOGGER.warning("Архив SYNOP не найден: %s", path)
                continue
            with path.open("r", encoding="utf-8-sig", newline="") as stream:
                for row in csv.DictReader(stream):
                    wmo = (row.get("WMO_ID") or "").strip()
                    if re.fullmatch(r"\d{5}", wmo):
                        result.add(wmo)
        LOGGER.info("Уникальных WMO ID в архивных SYNOP: %d", len(result))
        return result

    def build_station_catalog(self) -> None:
        # Сначала обновляем SYNOP-архивы: именно они определяют synop_seen.
        self.download_synop_block_archives()
        stations = self.fetch_oscar_stations()
        self.RAW_OSCAR_FILE.write_text(
            json.dumps(stations, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        synop_ids = self._load_previous_synop_ids()
        rows = []
        for station in stations:
            wmo_id = self._extract_wmo_id(station)
            primary_wigos = next(
                (item["wigosStationIdentifier"]
                 for item in station.get("wigosStationIdentifiers", [])
                 if isinstance(item, dict) and item.get("primary")
                 and item.get("wigosStationIdentifier")),
                station.get("wigosId", ""),
            )
            rows.append({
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
                "synop_seen": "yes" if wmo_id in synop_ids else "no",
            })

        self._write_csv(self.STATION_CATALOG_FILE, self.CATALOG_FIELDS, rows)
        known_wmo = {row["wmo_id"] for row in rows if row["wmo_id"]}
        unmatched = [{"wmo_id": wmo, "source": "OGIMET"}
                     for wmo in sorted(synop_ids - known_wmo)]
        self._write_csv(self.UNMATCHED_STATIONS_FILE, ["wmo_id", "source"], unmatched)

        LOGGER.info("OSCAR: %d станций; с WMO ID: %d; есть SYNOP: %d; не сопоставлено: %d",
                    len(rows), sum(bool(row["wmo_id"]) for row in rows),
                    sum(row["synop_seen"] == "yes" for row in rows), len(unmatched))
        LOGGER.info("Каталог станций: %s", self.STATION_CATALOG_FILE)

    # ------------------------------------------------------------------
    # Spatial selection of SYNOP stations
    # ------------------------------------------------------------------

    @staticmethod
    def _normalize_wmo(value: str) -> str:
        value = (value or "").strip()
        if not value:
            return ""
        try:
            number = float(value)
            if number.is_integer():
                value = str(int(number))
        except ValueError:
            pass
        return value.zfill(5) if value.isdigit() and len(value) <= 5 else ""

    def select_synop_stations(self) -> list[dict[str, str]]:
        if not self.STATION_CATALOG_FILE.exists():
            raise FileNotFoundError(
                f"Нет {self.STATION_CATALOG_FILE}. Сначала выполните build-stations."
            )
        lat_min, lat_max, lon_min, lon_max = self.MAP_BOUNDS
        with self.STATION_CATALOG_FILE.open("r", encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            required = {"wmo_id", "name", "latitude", "longitude", "station_type", "status"}
            missing = required - set(reader.fieldnames or [])
            if missing:
                raise ValueError(f"В stations.csv отсутствуют колонки: {sorted(missing)}")
            rows = list(reader)

        by_cell: dict[tuple[str, str], list[dict]] = {}
        for row in rows:
            wmo = self._normalize_wmo(row.get("wmo_id", ""))
            if not wmo:
                continue
            if (row.get("status") or "").strip().casefold() != "operational":
                continue
            if (row.get("station_type") or "").strip().casefold() != "land (fixed)":
                continue
            try:
                lat, lon = float(row["latitude"]), float(row["longitude"])
            except (TypeError, ValueError):
                continue
            if not (lat_min <= lat <= lat_max and lon_min <= lon <= lon_max):
                continue

            lat_bin = lat_min + math.floor((lat - lat_min) / self.GRID_LAT_STEP) * self.GRID_LAT_STEP
            lon_bin = lon_min + math.floor((lon - lon_min) / self.GRID_LON_STEP) * self.GRID_LON_STEP
            lat_center = lat_bin + self.GRID_LAT_STEP / 2
            lon_center = lon_bin + self.GRID_LON_STEP / 2
            distance = math.sqrt(
                (lat - lat_center) ** 2
                + ((lon - lon_center) * math.cos(math.radians(lat_center))) ** 2
            )
            item = dict(row)
            item.update({
                "wmo_id": wmo,
                "grid_lat_min": f"{lat_bin:g}",
                "grid_lon_min": f"{lon_bin:g}",
                "_distance": distance,
            })
            by_cell.setdefault((item["grid_lat_min"], item["grid_lon_min"]), []).append(item)

        selected = []
        for key in sorted(by_cell, key=lambda item: (float(item[0]), float(item[1]))):
            group = sorted(by_cell[key], key=lambda item: item["_distance"])
            for rank, station in enumerate(group[:self.STATIONS_PER_CELL], start=1):
                station["grid_candidates"] = str(len(group))
                station["grid_rank"] = str(rank)
                station.pop("_distance", None)
                selected.append(station)

        if not selected:
            raise RuntimeError("После фильтрации не осталось станций для выборки")
        fields = list(selected[0])
        for field in ("grid_lat_min", "grid_lon_min", "grid_candidates"):
            if field not in fields:
                fields.append(field)
        self._write_csv(self.SELECTED_STATIONS_FILE, fields, selected)
        LOGGER.info("Выбрано станций: %d; сетка %.1f° x %.1f°; файл: %s",
                    len(selected), self.GRID_LAT_STEP, self.GRID_LON_STEP,
                    self.SELECTED_STATIONS_FILE)
        return selected

    # ------------------------------------------------------------------
    # OGIMET SYNOP reports
    # ------------------------------------------------------------------

    @staticmethod
    def _canonical_synop_header(header: list[str]) -> dict[str, int] | None:
        normalized = [item.strip().strip('"').upper() for item in header]
        mapping = {}
        for canonical, aliases in MeteoDataManager.SYNOP_ALIASES.items():
            for index, value in enumerate(normalized):
                if value in aliases:
                    mapping[canonical] = index
                    break
        return mapping if set(mapping) == set(MeteoDataManager.SYNOP_FIELDS) else None

    @classmethod
    def _parse_ogimet_csv(cls, text: str, requested_wmo: str) -> list[dict[str, str]]:
        text = text.lstrip("\ufeff").strip()
        if not text:
            return []
        if "Status: 501" in text or "Sorry, you are overstressing" in text:
            raise RuntimeError("OGIMET перегружен (501)")
        parsed = list(csv.reader(io.StringIO(text)))
        if not parsed:
            return []
        header_map = cls._canonical_synop_header(parsed[0])
        data_rows = parsed[1:] if header_map else parsed
        if header_map is None:
            header_map = {name: index for index, name in enumerate(cls.SYNOP_FIELDS)}
        reports = []
        for fields in data_rows:
            if len(fields) < 7:
                continue
            row = {name: fields[index].strip() for name, index in header_map.items()}
            wmo = row["WMO_ID"].zfill(5)
            if wmo != requested_wmo:
                LOGGER.warning("Запрошен WMO %s, получен %s; запись пропущена", requested_wmo, wmo)
                continue
            row["WMO_ID"] = wmo
            reports.append(row)
        return reports

    def _load_selected_station_ids(self) -> list[str]:
        if not SYNOP_STATIONS_FILE.exists():
            raise FileNotFoundError(
                f"Нет {SYNOP_STATIONS_FILE}. Сначала выполните select-stations."
            )
        result = []
        with SYNOP_STATIONS_FILE.open("r", encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            if "wmo_id" not in (reader.fieldnames or []):
                raise ValueError("В stations_selected.csv нет колонки wmo_id")
            for row in reader:
                wmo = (row.get("wmo_id") or "").strip()
                if wmo.isdigit():
                    result.append(wmo.zfill(5))
        return list(dict.fromkeys(result))

    def _fetch_one_synop_station(self, wmo: str) -> list[dict[str, str]]:
        params = {"block": wmo, "begin": SYNOP_BEGIN, "end": SYNOP_END, "header": "yes"}
        url = f"{self.OGIMET_URL}?{urlencode(params)}"
        last_error = None
        headers = {
            "User-Agent": "Mozilla/5.0 (compatible; CartopyMeteo/1.0)",
            "Accept": "text/plain,text/csv,*/*",
        }
        for attempt in range(1, self.OGIMET_MAX_ATTEMPTS + 1):
            try:
                request = Request(url, headers=headers)
                with urlopen(request, timeout=OGIMET_TIMEOUT) as response:
                    body = response.read().decode("utf-8", errors="replace")
                return self._parse_ogimet_csv(body, wmo)
            except HTTPError as exc:
                last_error = exc
                if exc.code == 501 and attempt < self.OGIMET_MAX_ATTEMPTS:
                    LOGGER.warning("OGIMET 501 для %s; пауза %s сек.", wmo, OGIMET_OVERLOAD_WAIT)
                    time.sleep(OGIMET_OVERLOAD_WAIT)
                    continue
                if exc.code in (429, 500, 502, 503, 504) and attempt < self.OGIMET_MAX_ATTEMPTS:
                    time.sleep(15 * attempt)
                    continue
                break
            except (URLError, TimeoutError, OSError, RuntimeError) as exc:
                last_error = exc
                if isinstance(exc, RuntimeError) and "501" in str(exc) and attempt < self.OGIMET_MAX_ATTEMPTS:
                    time.sleep(OGIMET_OVERLOAD_WAIT)
                    continue
                if attempt < self.OGIMET_MAX_ATTEMPTS:
                    time.sleep(10 * attempt)
                    continue
                break
        raise RuntimeError(f"WMO {wmo}: запрос не выполнен: {last_error}")

    def download_synop(self) -> None:
        stations = self._load_selected_station_ids()
        if not stations:
            raise RuntimeError("Список станций пуст")
        all_reports: dict[tuple[str, ...], dict[str, str]] = {}
        failed = []
        LOGGER.info("Период SYNOP UTC: %s — %s", SYNOP_BEGIN, SYNOP_END)
        for index, wmo in enumerate(stations, start=1):
            LOGGER.info("[%d/%d] OGIMET WMO %s", index, len(stations), wmo)
            try:
                rows = self._fetch_one_synop_station(wmo)
                for row in rows:
                    key = (row["WMO_ID"], row["ANO"], row["MES"], row["DIA"],
                           row["HORA"], row["MINUTO"])
                    all_reports[key] = row
                LOGGER.info("WMO %s: получено сообщений %d", wmo, len(rows))
            except Exception as exc:
                LOGGER.error("%s", exc)
                failed.append({"WMO_ID": wmo, "ERROR": str(exc)})

            self._write_csv(SYNOP_OUTPUT_FILE, self.SYNOP_FIELDS, list(all_reports.values()))
            self._write_csv(SYNOP_FAILED_FILE, ["WMO_ID", "ERROR"], failed)
            if index < len(stations):
                time.sleep(self.synop_delay)

        LOGGER.info("SYNOP завершён: станций %d, сообщений %d, ошибок %d",
                    len(stations), len(all_reports), len(failed))
        LOGGER.info("Результат: %s; ошибки: %s", SYNOP_OUTPUT_FILE, SYNOP_FAILED_FILE)

    @staticmethod
    def _write_csv(path: Path, fields: list[str], rows: list[dict]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)

    # ------------------------------------------------------------------
    # Full workflow
    # ------------------------------------------------------------------

    def run_all(self, synop_hours: int = 6, timeout: int = 15, lookback_days: int = 2) -> None:
        self.update_environment(synop_hours, timeout, lookback_days)
        self.download_gfs()
        self.build_station_catalog()
        self.select_synop_stations()
        self.download_synop()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Единый менеджер загрузки GFS, каталога станций OSCAR и SYNOP OGIMET."
    )
    parser.add_argument(
        "command",
        choices=("update-env", "gfs", "build-stations", "select-stations", "synop", "all"),
        help="Операция: обновить .env, загрузить GFS, подготовить станции, загрузить SYNOP или выполнить всё",
    )
    parser.add_argument("--synop-hours", type=int, default=6)
    parser.add_argument("--timeout", type=int, default=15)
    parser.add_argument("--lookback-days", type=int, default=2)
    parser.add_argument("--delay", type=float, default=SYNOP_DELAY)
    args = parser.parse_args()

    manager = MeteoDataManager(synop_delay=args.delay)
    actions = {
        "update-env": lambda: manager.update_environment(
            args.synop_hours, args.timeout, args.lookback_days
        ),
        "gfs": manager.download_gfs,
        "build-stations": manager.build_station_catalog,
        "select-stations": manager.select_synop_stations,
        "synop": manager.download_synop,
        "all": lambda: manager.run_all(args.synop_hours, args.timeout, args.lookback_days),
    }
    actions[args.command]()


if __name__ == "__main__":
    main()
