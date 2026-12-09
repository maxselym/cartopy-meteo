from __future__ import annotations

import argparse
import csv
import io
import logging
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "synop"
STATIONS_FILE = DATA_DIR / "stations_selected.csv"
OUTPUT_FILE = DATA_DIR / "synop_selected.csv"
FAILED_FILE = DATA_DIR / "synop_failed_stations.csv"

URL = "http://www.ogimet.com/cgi-bin/getsynop"
TIMEOUT_SECONDS = 25
DELAY_BETWEEN_STATIONS = 3.0
OVERLOAD_WAIT_SECONDS = 120.0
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
    if not STATIONS_FILE.exists():
        raise FileNotFoundError(
            f"Нет {STATIONS_FILE}. Сначала запустите select_synop_stations.py"
        )

    result = []
    with STATIONS_FILE.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if "wmo_id" not in (reader.fieldnames or []):
            raise ValueError("В stations_selected.csv нет колонки wmo_id")
        for row in reader:
            wmo = (row.get("wmo_id") or "").strip()
            if wmo.isdigit():
                result.append(wmo.zfill(5))

    # preserve order and remove duplicates
    return list(dict.fromkeys(result))


def _canonical_header(header: list[str]) -> dict[str, int] | None:
    normalized = [item.strip().strip('"').upper() for item in header]
    mapping = {}
    for canonical, aliases in ALIASES.items():
        for index, value in enumerate(normalized):
            if value in aliases:
                mapping[canonical] = index
                break
    if set(mapping) == set(OUTPUT_FIELDS):
        return mapping
    return None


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
        # getsynop documented record layout:
        # station, year, month, day, hour, minute, raw SYNOP report
        header_map = {name: index for index, name in enumerate(OUTPUT_FIELDS)}

    reports = []
    for fields in data_rows:
        if len(fields) < 7:
            continue
        row = {
            name: fields[index].strip()
            for name, index in header_map.items()
        }
        wmo = row["WMO_ID"].zfill(5)
        if wmo != requested_wmo:
            LOGGER.warning(
                "Запросили WMO %s, получили %s; чужая запись пропущена",
                requested_wmo, wmo
            )
            continue
        row["WMO_ID"] = wmo
        reports.append(row)

    return reports


def fetch_one_station(wmo: str, begin: str, end: str) -> list[dict[str, str]]:
    params = {
        "block": wmo,  # Full five-digit WMO index: exact station prefix.
        "begin": begin,
        "end": end,
        "header": "yes",
    }
    url = f"{URL}?{urlencode(params)}"
    last_error = None

    for attempt in range(1, MAX_ATTEMPTS + 1):
        request = Request(url, headers=HEADERS)
        try:
            with urlopen(request, timeout=TIMEOUT_SECONDS) as response:
                body = response.read().decode("utf-8", errors="replace")
            return parse_ogimet_csv(body, wmo)

        except HTTPError as exc:
            last_error = exc
            if exc.code == 501 and attempt < MAX_ATTEMPTS:
                LOGGER.warning("OGIMET 501 для %s; пауза %.0f сек.", wmo, OVERLOAD_WAIT_SECONDS)
                time.sleep(OVERLOAD_WAIT_SECONDS)
                continue
            if exc.code in (429, 500, 502, 503, 504) and attempt < MAX_ATTEMPTS:
                time.sleep(15 * attempt)
                continue
            break

        except (URLError, TimeoutError, OSError, RuntimeError) as exc:
            last_error = exc
            if isinstance(exc, RuntimeError) and "501" in str(exc) and attempt < MAX_ATTEMPTS:
                LOGGER.warning("OGIMET 501 в теле ответа для %s; пауза %.0f сек.", wmo, OVERLOAD_WAIT_SECONDS)
                time.sleep(OVERLOAD_WAIT_SECONDS)
                continue
            if attempt < MAX_ATTEMPTS:
                time.sleep(10 * attempt)
                continue
            break

    raise RuntimeError(f"WMO {wmo}: запрос не выполнен: {last_error}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Последовательная загрузка SYNOP для разреженного списка станций OGIMET."
    )
    parser.add_argument("--begin", required=True, help="UTC YYYYMMDDHHmm")
    parser.add_argument("--end", required=True, help="UTC YYYYMMDDHHmm")
    parser.add_argument("--delay", type=float, default=DELAY_BETWEEN_STATIONS)
    args = parser.parse_args()

    if len(args.begin) != 12 or len(args.end) != 12 or not args.begin.isdigit() or not args.end.isdigit():
        parser.error("--begin и --end должны иметь формат YYYYMMDDHHmm")

    stations = load_station_ids()
    if not stations:
        raise RuntimeError("Список станций пуст")

    all_reports: dict[tuple[str, str, str, str, str, str], dict[str, str]] = {}
    failed = []

    for index, wmo in enumerate(stations, start=1):
        LOGGER.info("[%s/%s] OGIMET WMO %s", index, len(stations), wmo)
        try:
            rows = fetch_one_station(wmo, args.begin, args.end)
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

        # Sequential requests only; no parallel load on OGIMET.
        if index < len(stations):
            time.sleep(max(0.0, args.delay))

        # Save progress after each station so interruption does not lose results.
        with OUTPUT_FILE.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=OUTPUT_FIELDS)
            writer.writeheader()
            writer.writerows(all_reports.values())

        with FAILED_FILE.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=["WMO_ID", "ERROR"])
            writer.writeheader()
            writer.writerows(failed)

    LOGGER.info(
        "Завершено: станций %s, сообщений %s, ошибок %s",
        len(stations), len(all_reports), len(failed)
    )
    LOGGER.info("Результат: %s", OUTPUT_FILE)
    LOGGER.info("Ошибки: %s", FAILED_FILE)


if __name__ == "__main__":
    main()
