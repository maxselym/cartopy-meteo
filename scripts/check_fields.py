import numpy as np
import xarray as xr

GRIB_FILE = "download/data/gfs.t12z.pgrb2.0p25.f000"

filters = [
    ("MSLP", {"typeOfLevel": "meanSea", "shortName": "prmsl"}, ["prmsl"]),
    ("2m", {"typeOfLevel": "heightAboveGround", "level": 2}, ["t2m", "d2m", "r2"]),
    ("10m", {"typeOfLevel": "heightAboveGround", "level": 10}, ["u10", "v10"]),
    ("Surface", {"typeOfLevel": "surface"}, ["vis", "gust"]),
    ("500 hPa", {"typeOfLevel": "isobaricInhPa", "level": 500}, ["gh", "t", "u", "v"]),
    ("850 hPa", {"typeOfLevel": "isobaricInhPa", "level": 850}, ["gh", "t", "u", "v"]),
]

for title, flt, variables in filters:
    print(f"\n{'=' * 60}\n{title}")

    ds = xr.open_dataset(
        GRIB_FILE,
        engine="cfgrib",
        backend_kwargs={
            "filter_by_keys": flt,
            "indexpath": "",
        },
    )

    print("time:", ds.time.values)
    print("step:", ds.step.values)
    print("valid_time:", ds.valid_time.values)

    for name in variables:
        if name not in ds:
            print(f"{name}: отсутствует")
            continue

        da = ds[name]
        values = da.values
        print(
            f"{name}: "
            f"units={da.attrs.get('units')}, "
            f"min={np.nanmin(values):.2f}, "
            f"max={np.nanmax(values):.2f}"
        )

    ds.close()
