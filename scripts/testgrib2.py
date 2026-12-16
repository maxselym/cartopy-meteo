import xarray as xr

GRIB_FILE = "download/data/gfs.t12z.pgrb2.0p25.f000"

filters = [
    {"typeOfLevel": "meanSea", "shortName": "prmsl"},
    {"typeOfLevel": "heightAboveGround", "level": 2},
    {"typeOfLevel": "heightAboveGround", "level": 10},
    {"typeOfLevel": "surface"},
    {"typeOfLevel": "isobaricInhPa", "level": 500},
    {"typeOfLevel": "isobaricInhPa", "level": 850},
]

for flt in filters:
    print("\n", flt)
    try:
        ds = xr.open_dataset(
            GRIB_FILE,
            engine="cfgrib",
            backend_kwargs={
                "filter_by_keys": flt,
                "indexpath": "",
            },
        )
        print(ds)
        ds.close()
    except Exception as e:
        print(type(e).__name__, e)
