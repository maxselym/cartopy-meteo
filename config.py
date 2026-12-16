"""Общие настройки проекта из .env.

Переменные окружения ОС имеют приоритет над значениями файла .env.
Формат .env намеренно простой: KEY=VALUE, без подстановок и multiline.
"""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ENV_FILE = ROOT / ".env"


def _load_dotenv(path: Path = ENV_FILE) -> None:
    if not path.is_file():
        return

    for raw_line in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue

        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")

        if key and key not in os.environ:
            os.environ[key] = value


_load_dotenv()


def _required(name: str, default: str | None = None) -> str:
    value = os.getenv(name, default)
    if value is None or not value.strip():
        raise ValueError(f"Не задана переменная {name} в {ENV_FILE}")
    return value.strip()


def _integer(name: str, default: int) -> int:
    try:
        return int(_required(name, str(default)))
    except ValueError as exc:
        raise ValueError(f"{name} должна быть целым числом") from exc


METEO_DATE = _required("METEO_DATE")
if len(METEO_DATE) != 8 or not METEO_DATE.isdigit():
    raise ValueError("METEO_DATE должен иметь формат YYYYMMDD")

GFS_CYCLE = _required("GFS_CYCLE", "12")
if GFS_CYCLE not in {"00", "06", "12", "18"}:
    raise ValueError("GFS_CYCLE должен быть одним из: 00, 06, 12, 18")

GFS_FORECAST_HOUR = _required("GFS_FORECAST_HOUR", "000")
if len(GFS_FORECAST_HOUR) != 3 or not GFS_FORECAST_HOUR.isdigit():
    raise ValueError("GFS_FORECAST_HOUR должен иметь формат FFF, например 000 или 006")

SYNOP_BEGIN_HOUR = _integer("SYNOP_BEGIN_HOUR", 12)
SYNOP_END_HOUR = _integer("SYNOP_END_HOUR", 16)
if not (0 <= SYNOP_BEGIN_HOUR <= 23 and 0 <= SYNOP_END_HOUR <= 23):
    raise ValueError("Часы SYNOP должны находиться в диапазоне 0..23")
SYNOP_BEGIN = _required("SYNOP_BEGIN", f"{METEO_DATE}{SYNOP_BEGIN_HOUR:02d}00")
SYNOP_END = _required("SYNOP_END", f"{METEO_DATE}{SYNOP_END_HOUR:02d}59")
if (
    len(SYNOP_BEGIN) != 12
    or len(SYNOP_END) != 12
    or not SYNOP_BEGIN.isdigit()
    or not SYNOP_END.isdigit()
    or SYNOP_BEGIN > SYNOP_END
):
    raise ValueError("SYNOP_BEGIN и SYNOP_END должны быть YYYYMMDDHHMM и образовывать корректный интервал")

GFS_FILENAME = f"gfs.t{GFS_CYCLE}z.pgrb2.0p25.f{GFS_FORECAST_HOUR}"
GFS_OUTPUT_DIR = ROOT / _required("GFS_OUTPUT_DIR", "download/data")
GFS_FILE = GFS_OUTPUT_DIR / GFS_FILENAME

DOWNLOAD_TIMEOUT = _integer("DOWNLOAD_TIMEOUT", 180)
DOWNLOAD_RETRIES = _integer("DOWNLOAD_RETRIES", 3)
SYNOP_DELAY = float(_required("SYNOP_DELAY", "3"))
OGIMET_TIMEOUT = _integer("OGIMET_TIMEOUT", 25)
OGIMET_OVERLOAD_WAIT = _integer("OGIMET_OVERLOAD_WAIT", 120)

if DOWNLOAD_TIMEOUT <= 0 or DOWNLOAD_RETRIES < 1:
    raise ValueError("DOWNLOAD_TIMEOUT и DOWNLOAD_RETRIES должны быть положительными")
if SYNOP_DELAY < 0:
    raise ValueError("SYNOP_DELAY не может быть отрицательным")

# Путь к файлу можно переопределить, если используется нестандартный каталог.
SYNOP_STATIONS_FILE = ROOT / _required("SYNOP_STATIONS_FILE", "synop/stations_selected.csv")
SYNOP_OUTPUT_FILE = ROOT / _required("SYNOP_OUTPUT_FILE", "synop/synop_selected.csv")
SYNOP_FAILED_FILE = ROOT / _required("SYNOP_FAILED_FILE", "synop/synop_failed_stations.csv")

# Двузначные WMO-блоки для архивной выборки SYNOP.
SYNOP_BLOCKS_RAW = _required("SYNOP_BLOCKS", "20,27")
SYNOP_BLOCKS = tuple(dict.fromkeys(
    item.strip() for item in SYNOP_BLOCKS_RAW.split(",") if item.strip()
))
if not SYNOP_BLOCKS or any(
    len(item) != 2 or not item.isdigit() for item in SYNOP_BLOCKS
):
    raise ValueError("SYNOP_BLOCKS должен содержать двузначные номера через запятую")
