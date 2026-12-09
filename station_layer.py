from __future__ import annotations

import csv
import logging
from pathlib import Path
from typing import Any

import cartopy.crs as ccrs
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.offsetbox import AnnotationBbox, DrawingArea
from matplotlib.patches import Circle, Wedge

from synop_decoder import load_synop_reports, latest_report_per_station

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "synop"
STATIONS_FILE = DATA_DIR / "stations_selected.csv"

LOGGER = logging.getLogger(__name__)


def _load_station_catalog(path: Path) -> dict[str, dict[str, Any]]:
    stations: dict[str, dict[str, Any]] = {}

    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        required = {"wmo_id", "latitude", "longitude"}
        missing = required - set(reader.fieldnames or [])
        if missing:
            raise ValueError(
                f"{path}: отсутствуют обязательные колонки: {sorted(missing)}"
            )

        for row in reader:
            wmo_id = (row.get("wmo_id") or "").strip()
            if not wmo_id:
                continue

            try:
                latitude = float(row["latitude"])
                longitude = float(row["longitude"])
            except (TypeError, ValueError):
                LOGGER.warning("WMO %s: нет корректных координат", wmo_id)
                continue

            if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
                LOGGER.warning(
                    "WMO %s: координаты вне допустимого диапазона (%s, %s)",
                    wmo_id, latitude, longitude
                )
                continue

            stations[wmo_id] = {
                "name": row.get("name", ""),
                "latitude": latitude,
                "longitude": longitude,
            }

    return stations


def _pressure_code(pressure_hpa: float | None) -> str | None:
    """Traditional three-digit station-plot code for sea-level pressure."""
    if pressure_hpa is None:
        return None
    return f"{int(round(pressure_hpa * 10)) % 1000:03d}"


def _add_cloud_symbol(
    ax: plt.Axes,
    longitude: float,
    latitude: float,
    cloud_cover: int | None,
) -> None:
    """Draw a station circle with an octa-based cloud-cover fill."""
    size = 14
    center = size / 2
    radius = 5.3

    drawing = DrawingArea(size, size, 0, 0)
    drawing.add_artist(
        Circle(
            (center, center),
            radius,
            facecolor="white",
            edgecolor="black",
            linewidth=0.8,
        )
    )

    if cloud_cover is not None:
        cloud_cover = max(0, min(9, cloud_cover))
        if cloud_cover == 9:
            drawing.add_artist(
                Circle((center, center), radius, facecolor="black", edgecolor="none")
            )
        elif cloud_cover > 0:
            drawing.add_artist(
                Wedge(
                    (center, center),
                    radius,
                    90,
                    90 - 360 * cloud_cover / 8,
                    facecolor="black",
                    edgecolor="none",
                )
            )
            drawing.add_artist(
                Circle(
                    (center, center),
                    radius,
                    facecolor="none",
                    edgecolor="black",
                    linewidth=0.8,
                )
            )

    transform = ccrs.PlateCarree()._as_mpl_transform(ax)
    artist = AnnotationBbox(
        drawing,
        (longitude, latitude),
        xycoords=transform,
        frameon=False,
        pad=0,
        box_alignment=(0.5, 0.5),
        zorder=20,
    )
    ax.add_artist(artist)


def _add_station_text(
    ax: plt.Axes,
    longitude: float,
    latitude: float,
    report: dict[str, Any],
) -> None:
    transform = ccrs.PlateCarree()._as_mpl_transform(ax)

    labels = (
        (report.get("temperature"), (-8, 5), "right", "bottom"),
        (report.get("dew_point"), (-8, -5), "right", "top"),
        (_pressure_code(report.get("sea_level_pressure")), (8, 5), "left", "bottom"),
    )

    for value, offset, horizontal, vertical in labels:
        if value is None:
            continue
        text = f"{value:.0f}" if isinstance(value, (int, float)) else str(value)
        ax.annotate(
            text,
            xy=(longitude, latitude),
            xycoords=transform,
            xytext=offset,
            textcoords="offset points",
            ha=horizontal,
            va=vertical,
            fontsize=6.8,
            color="black",
            clip_on=True,
            zorder=21,
        )

    tendency = report.get("pressure_tendency")
    change = report.get("pressure_change")
    if tendency is not None and change is not None:
        amount = int(round(abs(change) * 10))
        text = f"{tendency}/{amount:02d}"
        ax.annotate(
            text,
            xy=(longitude, latitude),
            xycoords=transform,
            xytext=(8, -5),
            textcoords="offset points",
            ha="left",
            va="top",
            fontsize=6.2,
            color="black",
            clip_on=True,
            zorder=21,
        )


def add_station_plots(
    ax: plt.Axes,
    *,
    stations_file: Path = STATIONS_FILE,
    report_files: tuple[Path, ...] | None = None,
) -> dict[str, int]:
    """
    Add classical SYNOP station plots to an existing Cartopy GeoAxes.

    Existing map layers and GRIB/isobar fields are not modified.
    """
    stations = _load_station_catalog(stations_file)
    reports, decode_stats = load_synop_reports(report_files)
    latest = latest_report_per_station(reports)

    wind_lon: list[float] = []
    wind_lat: list[float] = []
    wind_u: list[float] = []
    wind_v: list[float] = []

    plotted = 0
    reports_without_station = 0

    for wmo_id, report in latest.items():
        station = stations.get(wmo_id)
        if station is None:
            reports_without_station += 1
            continue

        lon = station["longitude"]
        lat = station["latitude"]

        _add_cloud_symbol(ax, lon, lat, report.get("cloud_cover"))
        _add_station_text(ax, lon, lat, report)

        direction = report.get("wind_direction")
        speed_kt = report.get("wind_speed_kt")
        if direction is not None and speed_kt is not None and speed_kt > 0:
            # SYNOP direction is the direction FROM which wind blows.
            # u/v are meteorological flow components (towards east/north).
            import math

            angle = math.radians(direction)
            wind_u.append(-speed_kt * math.sin(angle))
            wind_v.append(-speed_kt * math.cos(angle))
            wind_lon.append(lon)
            wind_lat.append(lat)

        plotted += 1

    if wind_lon:
        ax.barbs(
            np.asarray(wind_lon, dtype=float),
            np.asarray(wind_lat, dtype=float),
            np.asarray(wind_u, dtype=float),
            np.asarray(wind_v, dtype=float),
            transform=ccrs.PlateCarree(),
            length=5,
            linewidth=0.65,
            color="black",
            pivot="tip",
            barb_increments={"half": 5, "full": 10, "flag": 50},
            zorder=19,
        )

    stats = {
        **decode_stats,
        "catalog_stations": len(stations),
        "stations_with_reports": len(latest),
        "plotted_stations": plotted,
        "reports_without_catalog_station": reports_without_station,
        "wind_barbs": len(wind_lon),
    }

    LOGGER.info("SYNOP station layer: %s", stats)
    print("SYNOP station layer:", stats)
    return stats
