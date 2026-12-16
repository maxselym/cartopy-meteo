# Cartopy Meteo

Проект строит приземную синоптическую карту Атлантика — Европа — Россия на основе двух независимых источников:

- **GFS GRIB2 (NOMADS)** — модельные поля.
- **SYNOP FM-12 (OGIMET)** — фактические наблюдения наземных станций.

## Структура

```text
cartopy-meteo/
├── main.py
├── config.py
├── grib_reader.py
├── station_layer.py
├── synop_decoder.py
├── synoptic_layer.py
├── download/
│   ├── __init__.py
│   ├── manager.py             # единый менеджер загрузки и подготовки данных
│   └── data/                  # локальные GRIB2, не коммитятся
├── scripts/                   # диагностика GRIB и подготовка Cartopy
├── synop/
│   ├── stations.csv           # полный каталог OSCAR
│   ├── stations_selected.csv  # пространственная выборка станций
│   ├── synop_selected.csv     # сообщения OGIMET
│   └── synop_failed_stations.csv
├── cartopy_data/
├── .env
├── .env.example
├── pyproject.toml
└── uv.lock
```

Все команды выполняются из корня проекта. Пути вычисляются относительно корня репозитория.

## Подготовка

Требуется Python 3.12+ и [uv](https://docs.astral.sh/uv/).

```bash
uv sync
cp .env.example .env
```

В Windows PowerShell:

```powershell
Copy-Item .env.example .env
```

Для Linux Mint/Ubuntu установите ecCodes:

```bash
sudo apt update
sudo apt install -y libeccodes0 libeccodes-data libeccodes-tools
```

## Единый менеджер данных

Вся логика получения данных и подготовки станций собрана в классе `MeteoDataManager` файла `download/manager.py`. Отдельные загрузчики и скрипты формирования каталога больше не используются.

### 1. Обновить параметры .env

```bash
uv run python -m download.manager update-env
```

Проверяются циклы GFS 00/06/12/18 UTC за последние дни. Выбирается последний доступный цикл; интервал SYNOP по умолчанию составляет шесть часов и заканчивается с часовым запасом на публикацию наблюдений.

Параметры можно изменить:

```bash
uv run python -m download.manager update-env --synop-hours 6 --timeout 15 --lookback-days 2
```

### 2. Загрузить GFS GRIB2

```bash
uv run python -m download.manager gfs
```

Запрашиваются поля проекта с NOMADS. Проверяется сигнатура GRIB2, загрузка выполняется во временный файл с последующим атомарным переименованием. Результат — `download/data/`.

### 3. Сформировать каталог станций OSCAR

```bash
uv run python -m download.manager build-stations
```

Данные загружаются из API OSCAR/Surface ВМО. Формируются:

- `synop/oscar_stations_raw.json` — исходный ответ API;
- `synop/stations.csv` — нормализованный каталог;
- `synop/stations_unmatched.csv` — WMO ID из архивных SYNOP, не сопоставленные с OSCAR.

### 4. Сформировать пространственную выборку

```bash
uv run python -m download.manager select-stations
```

Из каталога выбираются действующие наземные станции с WMO ID в пределах области карты. На каждую занятую ячейку сетки 2° широты × 4° долготы выбирается одна станция, ближайшая к центру ячейки. Результат — `synop/stations_selected.csv`.

Параметры сетки находятся в начале класса `MeteoDataManager` в `download/manager.py`: `GRID_LAT_STEP`, `GRID_LON_STEP`, `STATIONS_PER_CELL`.

### 5. Загрузить SYNOP с OGIMET

```bash
uv run python -m download.manager synop
```

Запросы выполняются последовательно, с паузой по умолчанию 3 секунды. При перегрузке предусмотрены ожидание и повторная попытка. Прогресс записывается после каждой станции.

Переопределить паузу:

```bash
uv run python -m download.manager synop --delay 3
```

Результаты:

- `synop/synop_selected.csv` — полученные сообщения;
- `synop/synop_failed_stations.csv` — ошибки по станциям.

### Порядок полного обновления данных

Команды выполняются последовательно, каждая отдельным запуском:

```bash
uv run python -m download.manager update-env
uv run python -m download.manager gfs
uv run python -m download.manager build-stations
uv run python -m download.manager select-stations
uv run python -m download.manager synop
uv run python main.py
```

Раздельный запуск важен: после обновления `.env` следующие команды заново читают актуальную конфигурацию.

## Построение карты

```bash
uv run python main.py
```

Программа читает MSLP из GRIB2 через `xarray/cfgrib`, строит изобары с интервалом 5 гПа, декодирует SYNOP FM-12 и отображает станционные модели MetPy.

## Диагностика

```bash
uv run python scripts/inventory.py
uv run python scripts/check_fields.py
uv run python scripts/testgrib2.py
```

Для ecCodes:

```bash
grib_ls download/data/gfs.t12z.pgrb2.0p25.f000
grib_ls -p shortName,Ni,Nj,numberOfPoints download/data/gfs.t12z.pgrb2.0p25.f000
```

Для глобальной сетки GFS 0.25° типичный размер — 1440 × 721 узел на поле. Одной сигнатуры GRIB недостаточно: проверяйте число точек, координаты, набор `shortName` и диапазоны значений.

## Cartopy и автономная работа

Предварительно загрузить Natural Earth:

```bash
uv run python scripts/getmaps.py
```

После загрузки каталог `cartopy_data/` можно перенести вместе с проектом. Построение карты будет офлайн при наличии всех необходимых географических наборов.

## Примечания

- GFS и SYNOP — независимые источники с разными расписаниями публикации.
- Наличие GFS `f000` в каталоге NOMADS не гарантирует успешность последующего CGI-запроса всех полей.
- Не убирайте задержку между запросами OGIMET без необходимости.
- `.env`, виртуальное окружение, кэш Cartopy и загруженные GRIB2 не хранятся в Git.
