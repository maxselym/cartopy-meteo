from eccodes import (
    codes_get,
    codes_grib_new_from_file,
    codes_release,
)

GRIB_FILE = "download/data/gfs.t12z.pgrb2.0p25.f000"

with open(GRIB_FILE, "rb") as f:
    count = 0

    while True:
        gid = codes_grib_new_from_file(f)
        if gid is None:
            break

        try:
            count += 1

            def get(key):
                try:
                    return codes_get(gid, key)
                except Exception:
                    return "-"

            print(
                f"{count:4} | "
                f"{get('shortName'):12} | "
                f"{get('name'):35} | "
                f"{get('typeOfLevel'):25} | "
                f"{get('level')}"
            )

        finally:
            codes_release(gid)

print(f"\nВсего сообщений GRIB: {count}")
