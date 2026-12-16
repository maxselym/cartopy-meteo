
import cartopy.feature as cfeature

scales = ["10m", "50m", "110m"]

datasets = [
    ("physical", "land"),
    ("physical", "ocean"),
    ("physical", "coastline"),
    ("physical", "lakes"),
    ("physical", "rivers_lake_centerlines"),
    ("cultural", "admin_0_countries"),
    ("cultural", "admin_0_boundary_lines_land"),
    ("cultural", "admin_1_states_provinces_lines"),
]

for scale in scales:
    print(f"\nЗагрузка Natural Earth {scale}")

    for category, name in datasets:
        feature = cfeature.NaturalEarthFeature(
            category=category,
            name=name,
            scale=scale
        )

        # Принудительно обращаемся к геометрии,
        # чтобы Cartopy скачал данные и сохранил в кэш.
        geometries = list(feature.geometries())

        print(f"OK: {category}/{name}: {len(geometries)}")

print("\nВсе наборы Natural Earth загружены.")
