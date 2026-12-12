"""Загрузка выбранных полей GFS 0.25° в формате GRIB2 через NOMADS."""
from __future__ import annotations

import logging
import os
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from config import (
    DOWNLOAD_RETRIES,
    DOWNLOAD_TIMEOUT,
    GFS_CYCLE,
    GFS_FILE,
    GFS_FORECAST_HOUR,
    METEO_DATE,
)

FILTER_URL = "https://nomads.ncep.noaa.gov/cgi-bin/filter_gfs_0p25.pl"
LOGGER = logging.getLogger("download_gfs")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")


def build_url() -> str:
    """Формирует запрос NOMADS для используемых проектом полей на глобальной сетке."""
    params = {
        "file": GFS_FILE.name,

        "var_PRMSL": "on",
        "var_TMP": "on",
        "var_DPT": "on",
        "var_RH": "on",
        "var_UGRD": "on",
        "var_VGRD": "on",
        "var_VIS": "on",
        "var_GUST": "on",

        "lev_mean_sea_level": "on",
        "lev_2_m_above_ground": "on",
        "lev_10_m_above_ground": "on",
        "lev_surface": "on",

        "subregion": "",
        "toplat": "90",
        "bottomlat": "-90",
        "leftlon": "0",
        "rightlon": "359.75",

        "dir": f"/gfs.{METEO_DATE}/{GFS_CYCLE}/atmos",
    }
    return f"{FILTER_URL}?{urlencode(params)}"


def download() -> None:
    url = build_url()
    GFS_FILE.parent.mkdir(parents=True, exist_ok=True)

    if GFS_FILE.is_file() and GFS_FILE.stat().st_size > 0:
        LOGGER.info("Файл уже существует: %s (%d байт)", GFS_FILE, GFS_FILE.stat().st_size)
        return

    temporary = GFS_FILE.with_name(GFS_FILE.name + ".part")
    headers = {
        "User-Agent": "CartopyMeteo/1.0",
        "Accept": "*/*",
        "Accept-Encoding": "identity",
    }
    last_error: Exception | None = None

    for attempt in range(1, DOWNLOAD_RETRIES + 1):
        try:
            LOGGER.info(
                "GFS %s cycle %s UTC, forecast f%s",
                METEO_DATE, GFS_CYCLE, GFS_FORECAST_HOUR,
            )
            LOGGER.info("NOMADS URL: %s", url)

            request = Request(url, headers=headers)
            with urlopen(request, timeout=DOWNLOAD_TIMEOUT) as response:
                status = getattr(response, "status", 200)
                if status != 200:
                    raise RuntimeError(f"HTTP {status}")

                content_length = response.headers.get("Content-Length")
                expected_size = (
                    int(content_length)
                    if content_length and content_length.isdigit()
                    else None
                )

                downloaded = 0
                with temporary.open("wb") as output:
                    while True:
                        chunk = response.read(1024 * 1024)
                        if not chunk:
                            break
                        output.write(chunk)
                        downloaded += len(chunk)

            if downloaded == 0:
                raise RuntimeError("Сервер вернул пустой файл")
            if expected_size is not None and downloaded != expected_size:
                raise RuntimeError(
                    f"Получено {downloaded} байт, ожидалось {expected_size}"
                )

            with temporary.open("rb") as check:
                signature = check.read(16)
            if len(signature) < 8 or signature[:4] != b"GRIB" or signature[7] != 2:
                raise RuntimeError(
                    "Ответ не распознан как GRIB2: проверьте доступность даты, "
                    "цикла и срока прогноза в NOMADS"
                )

            os.replace(temporary, GFS_FILE)
            LOGGER.info("Загрузка завершена: %s (%d байт)", GFS_FILE, downloaded)
            return

        except (HTTPError, URLError, TimeoutError, OSError, ValueError, RuntimeError) as exc:
            last_error = exc
            if temporary.exists():
                temporary.unlink()
            LOGGER.warning("Попытка %d/%d не удалась: %s", attempt, DOWNLOAD_RETRIES, exc)
            if attempt < DOWNLOAD_RETRIES:
                time.sleep(10 * attempt)

    raise RuntimeError(f"Не удалось загрузить GFS: {last_error}") from last_error


if __name__ == "__main__":
    download()
