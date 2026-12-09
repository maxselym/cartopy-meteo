import csv
from pathlib import Path

files = ["synop\\synop_27.csv", "synop\\synop_20.csv"]

for filename in files:
    print(f"\n=== {filename} ===")
    filepath = Path(filename)

    if not filepath.exists():
        print(f"Файл {filename} не найден.")
        continue

    with filepath.open(mode="r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        data = list(reader)

    print("Сообщений:", len(data))

    unique_wmo = {row["WMO_ID"] for row in data if "WMO_ID" in row}
    print("Уникальных WMO:", len(unique_wmo))

    print("Первые WMO ID:")
    for row in data[:10]:
        wmo_id = row.get("WMO_ID", "")
        hora = row.get("HORA", "")
        parte = row.get("PARTE", "")
        print(f"WMO_ID: {wmo_id:<10} | HORA: {hora:<10} | PARTE: {parte}")
