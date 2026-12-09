import cartopy.crs as ccrs
import numpy as np


def add_isobars(
    ax,
    data,
    latitude,
    longitude,
    interval=5,
):
    """
    Добавляет изобары MSLP на существующую карту.

    data      — давление в гПа
    latitude  — одномерный массив широт
    longitude — одномерный массив долгот
    interval  — шаг изобар в гПа
    """

    lon2d, lat2d = np.meshgrid(longitude, latitude)

    # Ограничиваем расчёт областью карты
    extent = ax.get_extent(crs=ccrs.PlateCarree())
    lon_min, lon_max, lat_min, lat_max = extent

    mask = (
        (lon2d >= lon_min)
        & (lon2d <= lon_max)
        & (lat2d >= lat_min)
        & (lat2d <= lat_max)
    )

    visible = np.where(mask, data, np.nan)

    data_min = np.nanmin(visible)
    data_max = np.nanmax(visible)

    # Уровни, кратные заданному шагу
    start = np.floor(data_min / interval) * interval
    stop = np.ceil(data_max / interval) * interval

    levels = np.arange(
        start,
        stop + interval,
        interval,
    )

    major_levels = levels[np.isclose(levels % 10, 0)]

    # Основные и промежуточные изобары
    contours = ax.contour(
        lon2d,
        lat2d,
        data,
        levels=levels,
        colors="black",
        linewidths=0.75,
        transform=ccrs.PlateCarree(),
        zorder=5,
    )

    # Более выразительные линии через 10 гПа
    major = ax.contour(
        lon2d,
        lat2d,
        data,
        levels=major_levels,
        colors="black",
        linewidths=1.15,
        transform=ccrs.PlateCarree(),
        zorder=6,
    )

    # Подписи давления
    ax.clabel(
        major,
        inline=True,
        inline_spacing=5,
        fmt="%d",
        fontsize=8,
        rightside_up=True,
    )

    return contours
