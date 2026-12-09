from pathlib import Path

import numpy as np
import xarray as xr

GRIB_FILE = Path(__file__).resolve().parent / "data" / "gfs.t12z.pgrb2.0p25.f000"


def read_group(path, filters, variables):
    """Открывает группу GRIB2 и загружает выбранные переменные."""
    with xr.open_dataset(
        path,
        engine="cfgrib",
        backend_kwargs={
            "filter_by_keys": filters,
            "indexpath": "",
        },
    ) as ds:
        missing = [name for name in variables if name not in ds]
        if missing:
            raise KeyError(f"В GRIB2 отсутствуют переменные: {missing}")

        result = {name: ds[name].values for name in variables}

        metadata = {
            "time": ds.time.values,
            "step": ds.step.values,
            "valid_time": ds.valid_time.values,
            "latitude": ds.latitude.values,
            "longitude": ds.longitude.values,
        }

    return result, metadata


def load_gfs_fields(path=GRIB_FILE):
    """Загружает поля для приземной синоптической карты."""

    path = Path(path)

    if not path.is_file():
        raise FileNotFoundError(f"GRIB2 не найден: {path}")

    fields = {}

    # Давление на уровне моря
    data, meta = read_group(
        path,
        {"typeOfLevel": "meanSea", "shortName": "prmsl"},
        ["prmsl"],
    )
    fields.update(data)

    # Температура, точка росы и влажность на 2 м
    data, _ = read_group(
        path,
        {"typeOfLevel": "heightAboveGround", "level": 2},
        ["t2m", "d2m", "r2"],
    )
    fields.update(data)

    # Ветер на 10 м
    data, _ = read_group(
        path,
        {"typeOfLevel": "heightAboveGround", "level": 10},
        ["u10", "v10"],
    )
    fields.update(data)

    # Видимость и порывы ветра
    data, _ = read_group(
        path,
        {"typeOfLevel": "surface"},
        ["vis", "gust"],
    )
    fields.update(data)

    # Преобразование единиц
    fields["mslp_hpa"] = fields["prmsl"] / 100.0

    fields["t2m_c"] = fields["t2m"] - 273.15
    fields["d2m_c"] = fields["d2m"] - 273.15

    fields["visibility_km"] = fields["vis"] / 1000.0

    # Скорость ветра на 10 м
    fields["wind_speed"] = np.hypot(
        fields["u10"],
        fields["v10"],
    )

    return {
        "fields": fields,
        "latitude": meta["latitude"],
        "longitude": meta["longitude"],
        "time": meta["time"],
        "step": meta["step"],
        "valid_time": meta["valid_time"],
    }


if __name__ == "__main__":
    result = load_gfs_fields()

    print("Срок данных:", result["valid_time"])
    print("Шаг прогноза:", result["step"])

    for name, values in result["fields"].items():
        print(
            f"{name:16s}",
            f"min={np.nanmin(values):9.2f}",
            f"max={np.nanmax(values):9.2f}",
        )
