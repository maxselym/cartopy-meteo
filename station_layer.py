from __future__ import annotations

import csv
import logging
from pathlib import Path
from typing import Any

import cartopy.crs as ccrs
import numpy as np
from metpy.plots import StationPlot
from metpy.plots.wx_symbols import pressure_tendency, sky_cover

# Используем существующий декодер SYNOP.
from synop_decoder import latest_report_per_station, load_synop_reports

LOGGER = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "synop"

STATIONS_FILE = DATA_DIR / "stations.csv"

# Координаты станций передаются в географических координатах.
DATA_CRS = ccrs.PlateCarree()

# --------------------------------------------------
# Оформление классического WMO-пуансона
# --------------------------------------------------

FONT_SIZE = 8
SPACING = 10

# Классическая станционная модель выводится одним цветом.
PLOT_COLOR = "#171717"

BARB_LENGTH = 5.5
BARB_LINEWIDTH = 0.65

# --------------------------------------------------
# Вспомогательные функции
# --------------------------------------------------


def _number(value: Any) -> float | None:
    if value is None:
        return None

    try:
        result = float(value)
    except (TypeError, ValueError):
        return None

    return result if np.isfinite(result) else None


def _load_station_coordinates() -> dict[str, tuple[float, float]]:
    """Загружает координаты WMO-станций из OSCAR CSV."""

    if not STATIONS_FILE.exists():
        raise FileNotFoundError(STATIONS_FILE)

    result: dict[str, tuple[float, float]] = {}

    with STATIONS_FILE.open(
        "r",
        encoding="utf-8-sig",
        newline="",
    ) as stream:
        reader = csv.DictReader(stream)

        required = {"wmo_id", "latitude", "longitude"}
        missing = required - set(reader.fieldnames or [])

        if missing:
            raise ValueError(f"В stations.csv отсутствуют колонки: {sorted(missing)}")

        for row in reader:
            wmo = (row.get("wmo_id") or "").strip()

            if len(wmo) != 5 or not wmo.isdigit():
                continue

            lat = _number(row.get("latitude"))
            lon = _number(row.get("longitude"))

            if lat is None or lon is None:
                continue

            if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                continue

            result[wmo] = (lon, lat)

    return result


def _pressure_code(value: Any) -> float:
    """
    Преобразует давление в стандартный трёхзначный код.

    Например:
        1013.2 -> 132
        998.7  -> 987
        1000.0 -> 000
    """

    pressure = _number(value)

    if pressure is None:
        return np.nan

    return int(round(pressure * 10)) % 1000


def _temperature(value: Any) -> float:
    """Температура в целых градусах Цельсия для компактного WMO-пуансона."""

    number = _number(value)

    if number is None:
        return np.nan

    return round(number)


def _pressure_change_code(value: Any) -> float:
    """
    Кодирует величину трёхчасового изменения давления в десятых гПа.

    Знак не выводится: направление изменения передаёт символ тенденции.
    Например, 1.2 гПа -> 12.
    """

    change = _number(value)

    if change is None:
        return np.nan

    return round(abs(change) * 10)


def _masked(values: list[float]) -> np.ma.MaskedArray:
    """Маскирует отсутствующие значения."""

    array = np.asarray(values, dtype=float)

    return np.ma.masked_invalid(array)


def _wind_components(
    direction: Any,
    speed: Any,
) -> tuple[float, float] | None:
    """
    Преобразует метеорологическое направление и скорость
    в компоненты U/V.

    Вход:
        direction — направление, откуда дует ветер, градусы.
        speed — скорость, узлы.

    Выход:
        U — восточная составляющая, узлы.
        V — северная составляющая, узлы.
    """

    direction = _number(direction)
    speed = _number(speed)

    if direction is None or speed is None:
        return None

    if not (0 <= direction <= 360) or speed < 0:
        return None

    angle = np.deg2rad(direction)

    u = -speed * np.sin(angle)
    v = -speed * np.cos(angle)

    return float(u), float(v)


# --------------------------------------------------
# Основная функция
# --------------------------------------------------


def add_station_plots(ax) -> dict[str, int]:
    """
    Добавляет SYNOP-пуансоны на существующую Cartopy-карту.

    Использует:
        stations.csv       — координаты OSCAR;
        synop_decoder.py   — декодирование SYNOP;
        MetPy StationPlot  — отрисовка станционных моделей.

    Возвращает статистику.
    """

    stats = {
        "catalog_stations": 0,
        "decoded_reports": 0,
        "latest_reports": 0,
        "matched_stations": 0,
        "plotted_stations": 0,
        "missing_coordinates": 0,
        "missing_wind": 0,
        "decode_errors": 0,
        "skipped_non_land": 0,
        "skipped_subhourly": 0,
    }

    # --------------------------------------------------
    # 1. Каталог станций
    # --------------------------------------------------

    coordinates = _load_station_coordinates()

    stats["catalog_stations"] = len(coordinates)

    # --------------------------------------------------
    # 2. Загрузка SYNOP
    # --------------------------------------------------

    reports, decode_stats = load_synop_reports()

    stats["decoded_reports"] = decode_stats["decoded"]
    stats["decode_errors"] = decode_stats["decode_errors"]
    stats["skipped_non_land"] = decode_stats["skipped_non_land"]
    stats["skipped_subhourly"] = decode_stats["skipped_subhourly"]

    latest = latest_report_per_station(reports)

    stats["latest_reports"] = len(latest)

    # --------------------------------------------------
    # 3. Сопоставление WMO и координат
    # --------------------------------------------------

    stations = []

    for wmo, report in latest.items():
        position = coordinates.get(wmo)

        if position is None:
            stats["missing_coordinates"] += 1
            continue

        lon, lat = position

        # Ограничиваем область карты.
        if not (-45 <= lon <= 60 and 40 <= lat <= 85):
            continue

        stations.append(
            {
                **report,
                "longitude": lon,
                "latitude": lat,
            }
        )

    stats["matched_stations"] = len(stations)

    if not stations:
        LOGGER.warning("Нет станций для отображения")
        return stats

    # --------------------------------------------------
    # 4. Подготовка координат
    # --------------------------------------------------

    longitude = np.array(
        [s["longitude"] for s in stations],
        dtype=float,
    )

    latitude = np.array(
        [s["latitude"] for s in stations],
        dtype=float,
    )

    # --------------------------------------------------
    # 5. Создание MetPy StationPlot
    # --------------------------------------------------

    plot = StationPlot(
        ax,
        longitude,
        latitude,
        transform=DATA_CRS,
        fontsize=FONT_SIZE,
        spacing=SPACING,
        color=PLOT_COLOR,
        zorder=20,
        clip_on=True,
    )

    # --------------------------------------------------
    # 6. Температура
    # --------------------------------------------------

    temperature = _masked([_temperature(s.get("temperature")) for s in stations])

    plot.plot_parameter(
        "NW",
        temperature,
        formatter=lambda value: f"{value:.0f}",
        fontsize=FONT_SIZE,
        color=PLOT_COLOR,
        fontweight="medium",
    )

    # --------------------------------------------------
    # 7. Точка росы
    # --------------------------------------------------

    dewpoint = _masked([_temperature(s.get("dew_point")) for s in stations])

    plot.plot_parameter(
        "SW",
        dewpoint,
        formatter=lambda value: f"{value:.0f}",
        fontsize=FONT_SIZE,
        color=PLOT_COLOR,
        fontweight="medium",
    )

    # --------------------------------------------------
    # 8. Давление на уровне моря
    # --------------------------------------------------

    pressure = _masked([_pressure_code(s.get("sea_level_pressure")) for s in stations])

    plot.plot_parameter(
        "NE",
        pressure,
        formatter=lambda value: f"{value:03.0f}",
        fontsize=FONT_SIZE,
        color=PLOT_COLOR,
    )

    # --------------------------------------------------
    # 9. Барическая тенденция
    # --------------------------------------------------

    tendency_indices = [
        i
        for i, s in enumerate(stations)
        if (val := _number(s.get("pressure_tendency"))) is not None and 0 <= val <= 8
    ]

    if tendency_indices:
        idx = np.asarray(tendency_indices)

        tendency_plot = StationPlot(
            ax,
            longitude[idx],
            latitude[idx],
            transform=DATA_CRS,
            fontsize=FONT_SIZE,
            spacing=SPACING,
            color=PLOT_COLOR,
            zorder=21,
            clip_on=True,
        )

        tendency_codes = np.array(
            [int(stations[i]["pressure_tendency"]) for i in tendency_indices]
        )

        tendency_plot.plot_symbol(
            "SE",
            tendency_codes,
            pressure_tendency,
            fontsize=FONT_SIZE,
            color=PLOT_COLOR,
        )

        changes = _masked(
            [
                _pressure_change_code(stations[i].get("pressure_change"))
                for i in tendency_indices
            ]
        )

        tendency_plot.plot_parameter(
            "S",
            changes,
            formatter=lambda value: f"{value:02.0f}",
            fontsize=FONT_SIZE - 1,
            color=PLOT_COLOR,
        )

    # --------------------------------------------------
    # 10. Облачность
    # --------------------------------------------------

    cloud_indices = [
        i
        for i, s in enumerate(stations)
        if (s.get("cloud_cover") is not None and 0 <= s["cloud_cover"] <= 8)
    ]

    if cloud_indices:
        idx = np.asarray(cloud_indices)

        cloud_plot = StationPlot(
            ax,
            longitude[idx],
            latitude[idx],
            transform=DATA_CRS,
            fontsize=FONT_SIZE,
            spacing=SPACING,
            color=PLOT_COLOR,
            zorder=22,
            clip_on=True,
        )

        cloud_codes = np.array([int(stations[i]["cloud_cover"]) for i in cloud_indices])

        cloud_plot.plot_symbol(
            "C",
            cloud_codes,
            sky_cover,
            fontsize=FONT_SIZE + 1,
            color=PLOT_COLOR,
        )

    # --------------------------------------------------
    # 11. Ветер — метеорологические барбы
    # --------------------------------------------------

    wind_indices = []
    wind_u = []
    wind_v = []

    for i, station in enumerate(stations):
        components = _wind_components(
            station.get("wind_direction"),
            station.get("wind_speed_kt"),
        )

        if components is None:
            stats["missing_wind"] += 1
            continue

        u, v = components

        wind_indices.append(i)
        wind_u.append(u)
        wind_v.append(v)

    if wind_indices:
        idx = np.asarray(wind_indices, dtype=np.intp)

        wind_plot = StationPlot(
            ax,
            longitude[idx],
            latitude[idx],
            transform=DATA_CRS,
            fontsize=FONT_SIZE,
            spacing=SPACING,
            color=PLOT_COLOR,
            zorder=23,
            clip_on=True,
        )

        wind_plot.plot_barb(
            np.asarray(wind_u),
            np.asarray(wind_v),
            length=BARB_LENGTH,
            linewidth=BARB_LINEWIDTH,
            pivot="tip",
            barb_increments={
                "half": 5,
                "full": 10,
                "flag": 50,
            },
        )

    # --------------------------------------------------
    # 12. Статистика
    # --------------------------------------------------

    stats["plotted_stations"] = len(stations)

    LOGGER.info(
        "SYNOP: каталог=%s, декодировано=%s, последние=%s, "
        "с координатами=%s, отображено=%s, без координат=%s, "
        "без ветра=%s, ошибок декодирования=%s, "
        "пропущено морских=%s, пропущено внечасовых=%s",
        stats["catalog_stations"],
        stats["decoded_reports"],
        stats["latest_reports"],
        stats["matched_stations"],
        stats["plotted_stations"],
        stats["missing_coordinates"],
        stats["missing_wind"],
        stats["decode_errors"],
        stats["skipped_non_land"],
        stats["skipped_subhourly"],
    )

    return stats
