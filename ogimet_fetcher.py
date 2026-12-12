from __future__ import annotations

import argparse
import csv
import io
import logging
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from config import (
    OGIMET_OVERLOAD_WAIT,
    OGIMET_TIMEOUT,
    SYNOP_BEGIN,
    SYNOP_DELAY,
    SYNOP_END,
    SYNOP_FAILED_FILE,
    SYNOP_OUTPUT_FILE,
    SYNOP_STATIONS_FILE,
)

URL = "http://www.ogimet.com/cgi-bin/getsynop"
MAX_ATTEMPTS = 2

HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; CartopyMeteo/1.0)",
    "Accept": "text/plain,text/csv,*/*",
}

OUTPUT_FIELDS = ["WMO_ID", "ANO", "MES", "DIA", "HORA", "MINUTO", "PARTE"]

ALIASES = {
    "WMO_ID": {"WMO_ID", "WMOIND", "STATION", "ESTACION"},
    "ANO": {"ANO", "YEAR"},
    "MES": {"MES", "MONTH"},
    "DIA": {"DIA", "DAY"},
    "HORA": {"HORA", "HOUR"},
    "MINUTO": {"MINUTO", "MIN", "MINUTE"},
    "PARTE": {"PARTE", "REPORT", "SYNOP"},
}

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
LOGGER = logging.getLogger("ogimet_fetcher")


def load_station_ids() -> list[str]:
    if not SYNOP_STATIONS_FILE.exists():
        raise FileNotFoundError(
            f"Нет {SYNOP_STATIONS_FILE}. Сначала подготовьте список выбранных станций."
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


def _canonical_header(header: list[str]) -> dict[str, int] | None:
    normalized = [item.strip().strip('"').upper() for item in header]
    mapping = {}
    for canonical, aliases in ALIASES.items():
        for index, value in enumerate(normalized):
            if value in aliases:
                mapping[canonical] = index
                break
    return mapping if set(mapping) == set(OUTPUT_FIELDS) else None


def parse_ogimet_csv(text: str, requested_wmo: str) -> list[dict[str, str]]:
    text = text.lstrip("\ufeff").strip()
    if not text:
        return []

    if "Status: 501" in text or "Sorry, you are overstressing" in text:
        raise RuntimeError("OGIMET перегружен (501)")

    parsed = list(csv.reader(io.StringIO(text)))
    if not parsed:
        return []

    header_map = _canonical_header(parsed[0])
    data_rows = parsed[1:] if header_map else parsed

    if header_map is None:
        header_map = {name: index for index, name in enumerate(OUTPUT_FIELDS)}

    reports = []
    for fields in data_rows:
        if len(fields) < 7:
            continue
        row = {name: fields[index].strip() for name, index in header_map.items()}
        wmo = row["WMO_ID"].zfill(5)
        if wmo != requested_wmo:
            LOGGER.warning("Запросили WMO %s, получили %s; запись пропущена", requested_wmo, wmo)
            continue
        row["WMO_ID"] = wmo
        reports.append(row)

    return reports


def fetch_one_station(wmo: str) -> list[dict[str, str]]:
    params = {
        "block": wmo,
        "begin": SYNOP_BEGIN,
        "end": SYNOP_END,
        "header": "yes",
    }
    url = f"{URL}?{urlencode(params)}"
    last_error = None

    for attempt in range(1, MAX_ATTEMPTS + 1):
        request = Request(url, headers=HEADERS)
        try:
            with urlopen(request, timeout=OGIMET_TIMEOUT) as response:
                body = response.read().decode("utf-8", errors="replace")
            return parse_ogimet_csv(body, wmo)

        except HTTPError as exc:
            last_error = exc
            if exc.code == 501 and attempt < MAX_ATTEMPTS:
                LOGGER.warning("OGIMET 501 для %s; пауза %s сек.", wmo, OGIMET_OVERLOAD_WAIT)
                time.sleep(OGIMET_OVERLOAD_WAIT)
                continue
            if exc.code in (429, 500, 502, 503, 504) and attempt < MAX_ATTEMPTS:
                time.sleep(15 * attempt)
                continue
            break

        except (URLError, TimeoutError, OSError, RuntimeError) as exc:
            last_error = exc
            if isinstance(exc, RuntimeError) and "501" in str(exc) and attempt < MAX_ATTEMPTS:
                time.sleep(OGIMET_OVERLOAD_WAIT)
                continue
            if attempt < MAX_ATTEMPTS:
                time.sleep(10 * attempt)
                continue
            break

    raise RuntimeError(f"WMO {wmo}: запрос не выполнен: {last_error}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Последовательная загрузка SYNOP за период из .env."
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=SYNOP_DELAY,
        help="Пауза между запросами в секундах (по умолчанию SYNOP_DELAY из .env)",
    )
    args = parser.parse_args()

    stations = load_station_ids()
    if not stations:
        raise RuntimeError("Список станций пуст")

    SYNOP_OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    SYNOP_FAILED_FILE.parent.mkdir(parents=True, exist_ok=True)

    all_reports: dict[tuple[str, str, str, str, str, str], dict[str, str]] = {}
    failed = []

    LOGGER.info("Период SYNOP UTC: %s — %s", SYNOP_BEGIN, SYNOP_END)

    for index, wmo in enumerate(stations, start=1):
        LOGGER.info("[%s/%s] OGIMET WMO %s", index, len(stations), wmo)
        try:
            rows = fetch_one_station(wmo)
            for row in rows:
                key = (
                    row["WMO_ID"], row["ANO"], row["MES"], row["DIA"],
                    row["HORA"], row["MINUTO"]
                )
                all_reports[key] = row
            LOGGER.info("WMO %s: получено сообщений %s", wmo, len(rows))
        except Exception as exc:
            LOGGER.error("%s", exc)
            failed.append({"WMO_ID": wmo, "ERROR": str(exc)})

        if index < len(stations):
            time.sleep(max(0.0, args.delay))

        # Сохраняем прогресс после каждой станции.
        with SYNOP_OUTPUT_FILE.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=OUTPUT_FIELDS)
            writer.writeheader()
            writer.writerows(all_reports.values())

        with SYNOP_FAILED_FILE.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=["WMO_ID", "ERROR"])
            writer.writeheader()
            writer.writerows(failed)

    LOGGER.info(
        "Завершено: станций %s, сообщений %s, ошибок %s",
        len(stations), len(all_reports), len(failed)
    )
    LOGGER.info("Результат: %s", SYNOP_OUTPUT_FILE)
    LOGGER.info("Ошибки: %s", SYNOP_FAILED_FILE)


if __name__ == "__main__":
    main()
