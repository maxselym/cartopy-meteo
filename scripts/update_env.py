from __future__ import annotations

import argparse
import re
import sys
import urllib.error
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENV_FILE = ROOT / ".env"
NOMADS_ROOT = "https://nomads.ncep.noaa.gov/pub/data/nccf/com/gfs/prod"
CYCLES = (18, 12, 6, 0)
USER_AGENT = "CartopyMeteo/1.0"


def gfs_url(cycle_time: datetime) -> str:
    date = cycle_time.strftime("%Y%m%d")
    cycle = cycle_time.strftime("%H")
    filename = f"gfs.t{cycle}z.pgrb2.0p25.f000"
    return f"{NOMADS_ROOT}/gfs.{date}/{cycle}/atmos/{filename}"


def is_available(url: str, timeout: int) -> bool:
    headers = {"User-Agent": USER_AGENT}
    try:
        request = urllib.request.Request(url, headers=headers, method="HEAD")
        with urllib.request.urlopen(request, timeout=timeout) as response:
            if response.status == 200:
                return True
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, OSError):
        pass

    # Some mirrors/proxies do not implement HEAD; request only the first bytes.
    try:
        headers["Range"] = "bytes=0-15"
        request = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(request, timeout=timeout) as response:
            prefix = response.read(16)
            return response.status in (200, 206) and prefix.startswith(b"GRIB")
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, OSError):
        return False


def latest_available_cycle(now: datetime, timeout: int, lookback_days: int = 2) -> datetime:
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    candidates = []
    for day_offset in range(lookback_days + 1):
        day = today - timedelta(days=day_offset)
        for hour in CYCLES:
            candidate = day.replace(hour=hour)
            if candidate <= now:
                candidates.append(candidate)

    for candidate in sorted(candidates, reverse=True):
        url = gfs_url(candidate)
        print(f"Проверка GFS {candidate:%Y-%m-%d %H} UTC: {url}")
        if is_available(url, timeout):
            return candidate

    raise RuntimeError(
        f"Не найден доступный цикл GFS за последние {lookback_days + 1} суток"
    )


def update_env(values: dict[str, str]) -> None:
    if ENV_FILE.exists():
        lines = ENV_FILE.read_text(encoding="utf-8-sig").splitlines()
    else:
        example = ROOT / ".env.example"
        lines = example.read_text(encoding="utf-8-sig").splitlines() if example.exists() else []

    keys = set(values)
    written: set[str] = set()
    output: list[str] = []
    for line in lines:
        match = re.match(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=", line)
        if match and match.group(1) in keys:
            key = match.group(1)
            if key not in written:
                output.append(f"{key}={values[key]}")
                written.add(key)
        else:
            output.append(line)

    for key, value in values.items():
        if key not in written:
            output.append(f"{key}={value}")

    temporary = ENV_FILE.with_suffix(".env.tmp")
    temporary.write_text("\n".join(output).rstrip() + "\n", encoding="utf-8")
    temporary.replace(ENV_FILE)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Выбрать последний доступный цикл GFS и актуальный интервал SYNOP."
    )
    parser.add_argument("--synop-hours", type=int, default=6, help="Длина интервала SYNOP (1..24 ч)")
    parser.add_argument("--timeout", type=int, default=15, help="Тайм-аут проверки NOMADS, секунд")
    parser.add_argument("--lookback-days", type=int, default=2, help="Глубина поиска циклов GFS")
    args = parser.parse_args()

    if not 1 <= args.synop_hours <= 24:
        parser.error("--synop-hours должен быть в диапазоне 1..24")
    if args.timeout <= 0 or args.lookback_days < 0:
        parser.error("--timeout должен быть положительным, --lookback-days неотрицательным")

    now = datetime.now(UTC)
    cycle = latest_available_cycle(now, args.timeout, args.lookback_days)

    # Заканчиваем интервал на последнем завершённом часовом рубеже,
    # отступая один час от текущего времени для задержки публикации наблюдений.
    synop_end = (now - timedelta(hours=1)).replace(minute=0, second=0, microsecond=0)
    synop_begin = synop_end - timedelta(hours=args.synop_hours)

    values = {
        "METEO_DATE": cycle.strftime("%Y%m%d"),
        "GFS_CYCLE": cycle.strftime("%H"),
        "GFS_FORECAST_HOUR": "000",
        "SYNOP_BEGIN": synop_begin.strftime("%Y%m%d%H%M"),
        "SYNOP_END": synop_end.strftime("%Y%m%d%H%M"),
        "GFS_OUTPUT_DIR": "download/data",
    }
    update_env(values)

    print("\n.env обновлён:")
    for key, value in values.items():
        print(f"{key}={value}")
    print(f"Цикл GFS: {cycle:%Y-%m-%d %H} UTC")
    print(f"Интервал SYNOP: {synop_begin:%Y-%m-%d %H:%M} — {synop_end:%Y-%m-%d %H:%M} UTC")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        raise SystemExit(1)
