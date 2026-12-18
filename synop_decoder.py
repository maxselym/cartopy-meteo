from __future__ import annotations

import csv
import logging
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from pymetdecoder import synop as synop_module

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "synop"
REPORT_FILES = (DATA_DIR / "synop_selected.csv",)

LOGGER = logging.getLogger(__name__)
_DECODER = synop_module.SYNOP()


def _value(data: dict[str, Any], *path: str) -> Any:
    """Safely read pymetdecoder's nested {'value': ...} structures."""
    current: Any = data
    for key in path:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    if isinstance(current, dict):
        return current.get("value")
    return current


def _float_or_none(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _int_or_none(value: Any) -> int | None:
    number = _float_or_none(value)
    return int(number) if number is not None else None


def _wind_speed_to_knots(speed: float | None, unit: str | None) -> float | None:
    if speed is None:
        return None

    normalized = (unit or "").strip().upper()
    if normalized in {"KT", "KTS", "KNOT", "KNOTS"}:
        return speed
    if normalized in {"M/S", "M S-1", "M.S-1"}:
        return speed * 1.943844492
    LOGGER.warning("Неизвестная единица скорости ветра %r; скорость пропущена", unit)
    return None


def _prepare_synop_message(raw_message: str) -> str:
    """
    Remove isolated groups that the installed pymetdecoder cannot decode.

    A 4/xxx pressure group in section 1 means that the pressure value is
    missing; it must not invalidate the remaining observation. The 55408
    supplementary group is also unsupported by the current decoder build.
    """
    tokens = raw_message.replace("=", " ").split()
    prepared: list[str] = []
    section_3 = False

    for token in tokens:
        if token == "333":
            section_3 = True
            prepared.append(token)
            continue

        if not section_3 and re.fullmatch(r"4/[0-9/]{3}", token):
            LOGGER.debug("Пропущена группа давления без значения: %s", token)
            continue

        if section_3 and token == "55408":
            LOGGER.debug("Пропущена неподдерживаемая дополнительная группа: %s", token)
            continue

        prepared.append(token)

    return " ".join(prepared)


def decode_synop_row(row: dict[str, str]) -> dict[str, Any]:
    """
    Decode one OGIMET CSV row containing a complete land SYNOP (AAXX).

    The CSV timestamp is authoritative for ordering. The YYGG part inside
    FM-12 is checked against its day/hour to catch inconsistent source rows.
    """
    wmo_id = (row.get("WMO_ID") or "").strip()
    if not re.fullmatch(r"\d{5}", wmo_id):
        raise ValueError(f"Некорректный WMO_ID: {wmo_id!r}")

    raw_message = (row.get("PARTE") or "").strip()
    message = _prepare_synop_message(raw_message)
    if not message.startswith("AAXX"):
        raise ValueError(f"{wmo_id}: ожидалась наземная депеша AAXX")

    decoded = _DECODER.decode(message)

    decoded_wmo = str(_value(decoded, "station_id") or "").strip()
    if decoded_wmo and decoded_wmo != wmo_id:
        raise ValueError(
            f"WMO_ID CSV ({wmo_id}) не совпадает с IIiii в сообщении ({decoded_wmo})"
        )

    # YYGG in FM-12 is the observation day/hour. The OGIMET CSV HORA
    # can differ from YYGG, so use CSV only as the calendar anchor and
    # FM-12 as the authoritative observation time.
    csv_anchor = datetime(
        int(row["ANO"]),
        int(row["MES"]),
        int(row["DIA"]),
        tzinfo=UTC,
    )

    message_day = _int_or_none(_value(decoded, "obs_time", "day"))
    message_hour = _int_or_none(_value(decoded, "obs_time", "hour"))

    if message_day is None or message_hour is None:
        raise ValueError(f"{wmo_id}: в FM-12 не удалось определить YYGG")

    # Handle a report close to a month boundary (e.g. CSV date on day 1,
    # message YYGG on day 31) without guessing the month.
    candidate_dates = [
        csv_anchor.replace(day=csv_anchor.day) + timedelta(days=delta)
        for delta in (-1, 0, 1)
    ]
    matching_dates = [d for d in candidate_dates if d.day == message_day]
    if not matching_dates:
        raise ValueError(
            f"{wmo_id}: день YYGG ({message_day}) не согласуется с датой CSV "
            f"({csv_anchor.date()})"
        )

    observation_date = min(
        matching_dates,
        key=lambda d: abs((d - csv_anchor).total_seconds()),
    )
    obs_time = observation_date.replace(
        hour=message_hour,
        minute=0,
        second=0,
        microsecond=0,
    )

    wind_direction = _float_or_none(_value(decoded, "surface_wind", "direction"))
    wind_speed_raw = _float_or_none(_value(decoded, "surface_wind", "speed"))
    wind_unit = None
    surface_wind = decoded.get("surface_wind") or {}

    wind_speed_obj = (
        surface_wind.get("speed") if isinstance(surface_wind, dict) else None
    )

    if isinstance(wind_speed_obj, dict):
        wind_unit = wind_speed_obj.get("unit")

    return {
        "wmo_id": wmo_id,
        "observation_time": obs_time,
        "temperature": _float_or_none(_value(decoded, "air_temperature")),
        "dew_point": _float_or_none(_value(decoded, "dewpoint_temperature")),
        "cloud_cover": _int_or_none(_value(decoded, "cloud_cover")),
        "wind_direction": wind_direction,
        "wind_speed_kt": _wind_speed_to_knots(wind_speed_raw, wind_unit),
        "wind_unit_source": wind_unit,
        "station_pressure": _float_or_none(_value(decoded, "station_pressure")),
        "sea_level_pressure": _float_or_none(_value(decoded, "sea_level_pressure")),
        "pressure_tendency": _int_or_none(
            _value(decoded, "pressure_tendency", "tendency")
        ),
        "pressure_change": _float_or_none(
            _value(decoded, "pressure_tendency", "change")
        ),
        "raw_message": raw_message,
    }


def load_synop_reports(
    files: tuple[Path, ...] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Read and decode all available reports; isolate errors to individual rows."""
    paths = files or REPORT_FILES
    reports: list[dict[str, Any]] = []
    stats = {
        "files_found": 0,
        "rows_read": 0,
        "decoded": 0,
        "decode_errors": 0,
        "skipped_non_land": 0,
        "skipped_subhourly": 0,
    }

    for path in paths:
        if not path.exists():
            LOGGER.warning("SYNOP-файл не найден: %s", path)
            continue

        stats["files_found"] += 1
        with path.open("r", encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            required = {"WMO_ID", "ANO", "MES", "DIA", "HORA", "PARTE"}
            missing = required - set(reader.fieldnames or [])
            if missing:
                raise ValueError(
                    f"{path}: отсутствуют обязательные колонки CSV: {sorted(missing)}"
                )

            for row_number, row in enumerate(reader, start=2):
                stats["rows_read"] += 1

                # Ship reports (OOXX/BBXX) are not land-station plots.
                raw_message = (row.get("PARTE") or "").strip()
                report_type = raw_message.split(maxsplit=1)[0] if raw_message else ""
                if report_type != "AAXX":
                    stats["skipped_non_land"] += 1
                    continue

                # This layer plots hourly synoptic observations. Automatic
                # 10-minute reports have the same YYGG hour and would otherwise
                # compete with the hourly report for the same station/time.
                minute = (row.get("MINUTO") or "").strip()
                if minute and minute != "00":
                    stats["skipped_subhourly"] += 1
                    continue

                try:
                    reports.append(decode_synop_row(row))
                    stats["decoded"] += 1
                except Exception as exc:
                    stats["decode_errors"] += 1
                    LOGGER.warning(
                        "%s:%s: ошибка декодирования WMO %s: %s",
                        path.name,
                        row_number,
                        row.get("WMO_ID", "?"),
                        exc,
                    )

    # If two sources contain the same station and observation time, keep one.
    unique: dict[tuple[str, datetime], dict[str, Any]] = {}
    for report in reports:
        key = (report["wmo_id"], report["observation_time"])
        unique[key] = report

    return list(unique.values()), stats


def latest_report_per_station(
    reports: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Return the latest observation independently for every WMO station."""
    latest: dict[str, dict[str, Any]] = {}
    for report in reports:
        wmo_id = report["wmo_id"]
        previous = latest.get(wmo_id)
        if (
            previous is None
            or report["observation_time"] > previous["observation_time"]
        ):
            latest[wmo_id] = report
    return latest
