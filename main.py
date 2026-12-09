from pathlib import Path

import cartopy
import cartopy.crs as ccrs
import cartopy.feature as cfeature
import matplotlib.pyplot as plt

# --------------------------------------------------
# Каталог географических данных
# --------------------------------------------------

DATA_DIR = Path(__file__).resolve().parent / "cartopy_data"
DATA_DIR.mkdir(parents=True, exist_ok=True)

cartopy.config["data_dir"] = str(DATA_DIR)

print(f"Cartopy data: {DATA_DIR}")

# --------------------------------------------------
# Проекция синоптической карты
# --------------------------------------------------

projection = ccrs.LambertConformal(
    central_longitude=25, central_latitude=55, standard_parallels=(45, 65)
)

# --------------------------------------------------
# Создание карты
# --------------------------------------------------

fig = plt.figure(figsize=(16, 10))

ax = fig.add_subplot(1, 1, 1, projection=projection)

# Атлантика — Европа — Россия до Урала
ax.set_extent([-45, 60, 40, 85], crs=ccrs.PlateCarree())

# --------------------------------------------------
# Географическая основа
# --------------------------------------------------

ax.add_feature(cfeature.OCEAN.with_scale("10m"), facecolor="#e8f1f7", zorder=0)

ax.add_feature(cfeature.LAND.with_scale("10m"), facecolor="#f5f3ed", zorder=1)

ax.add_feature(
    cfeature.LAKES.with_scale("10m"),
    facecolor="#e8f1f7",
    edgecolor="#78909c",
    linewidth=0.3,
    zorder=2,
)

ax.add_feature(
    cfeature.COASTLINE.with_scale("10m"), edgecolor="#333333", linewidth=0.65, zorder=3
)

ax.add_feature(
    cfeature.BORDERS.with_scale("10m"), edgecolor="#777777", linewidth=0.55, zorder=4
)

ax.add_feature(
    cfeature.RIVERS.with_scale("10m"), edgecolor="#8ba9bd", linewidth=0.35, zorder=2
)

# --------------------------------------------------
# Географическая сетка
# --------------------------------------------------

gl = ax.gridlines(
    crs=ccrs.PlateCarree(),
    draw_labels=True,
    linewidth=0.45,
    color="gray",
    alpha=0.55,
    linestyle="--",
    x_inline=False,
    y_inline=False,
)

gl.top_labels = False
gl.right_labels = False
gl.xlabel_style = {"size": 9}
gl.ylabel_style = {"size": 9}

# --------------------------------------------------
# Оформление
# --------------------------------------------------

ax.set_title("СИНОПТИЧЕСКАЯ КАРТА\nАТЛАНТИКА — ЕВРОПА — РОССИЯ", fontsize=15, pad=15)


from grib_reader import load_gfs_fields
from synoptic_layer import add_isobars

gfs = load_gfs_fields()

add_isobars(
    ax,
    gfs["fields"]["mslp_hpa"],
    gfs["latitude"],
    gfs["longitude"],
    interval=5,
)

from station_layer import add_station_plots

synop_stats = add_station_plots(ax)

print("SYNOP:", synop_stats)


plt.tight_layout()
plt.show()
