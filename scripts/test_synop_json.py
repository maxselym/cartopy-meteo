import re
from pathlib import Path


def search_wmo_in_raw_json(
    file_path: Path,
    wmo_list: list[str],
    max_matches: int = 2,
    before_chars: int = 150,
    after_chars: int = 200,
) -> None:
    if not file_path.exists():
        print(f"Ошибка: файл '{file_path}' не найден.")
        return

    text = file_path.read_text(encoding="utf-8")

    for wmo in wmo_list:
        pattern = rf"(?<!\d){re.escape(wmo)}(?!\d)"
        matches = list(re.finditer(pattern, text))

        print(f"\nWMO {wmo}: найдено {len(matches)} вхождений")

        for i, match in enumerate(matches[:max_matches], start=1):
            start = max(0, match.start() - before_chars)
            end = min(len(text), match.end() + after_chars)
            snippet = text[start:end].replace("\n", " ").replace("\r", "")
            print(f"  [{i}] ...{snippet}...")


def main() -> None:
    raw_json_path = Path(__file__).resolve().parents[1] / "synop" / "oscar_stations_raw.json"

    missing_wmo = [
        "20069",
        "20087",
        "20292",
        "20471",
        "20476",
        "20667",
        "20674",
        "20871",
        "20891",
        "20967",
        "20978",
        "20982",
    ]

    search_wmo_in_raw_json(raw_json_path, missing_wmo)


if __name__ == "__main__":
    main()
