from pathlib import Path

import requests

BASE_URL = "http://www.ogimet.com/cgi-bin/getsynop"
HEADERS = {"User-Agent": "Mozilla/5.0"}

BLOCKS = ["27", "20"]
BEGIN = "202612091200"
END = "202612091800"

with requests.Session() as session:
    session.headers.update(HEADERS)

    for block in BLOCKS:
        params = {
            "block": block,
            "begin": BEGIN,
            "end": END,
            "header": "yes",
        }
        response = session.get(BASE_URL, params=params, timeout=30)
        response.raise_for_status()

        out_file = Path(f"synop_{block}.csv")
        out_file.write_bytes(response.content)
        print(f"Сохранено: {out_file} ({len(response.content)} байт)")
