
import pandas as pd
import time

# Запоминаем время начала загрузки
start = time.perf_counter()

# Определяем необходимые столбцы
columns = [
    "price",
    "year",
    "manufacturer",
    "model",
    "condition",
    "cylinders",
    "fuel",
    "odometer",
    "transmission",
    "drive",
    "type",
    "paint_color",
    "title_status",
    "state",
    "posting_date"
]

# Загружаем данные
df = pd.read_csv(
    "data/raw/vehicles.csv",
    usecols=columns
)

# Выводим первые 10 строк
print("\nПервые 10 записей:")
print(df.head(10).to_string(index=False))

# Количество строк и столбцов
print("\nРазмерность:")
print(df.shape)

# Типы данных
print("\nТипы данных:")
print(df.dtypes)

# Потребление оперативной памяти
memory = df.memory_usage(deep=True).sum()

print(f"\nПамять DataFrame: {memory / 1024**2:.2f} МБ")

# Время загрузки
elapsed = time.perf_counter() - start

print(f"Время выполнения: {elapsed:.2f} сек.")


# Анализ отсутствующих значений
print("\nОтсутствующие значения:")

missing = df.isna().sum()

print(missing.sort_values(ascending=False))

# Процент отсутствующих значений
print("\nПроцент отсутствующих значений:")

missing_percent = df.isna().mean() * 100

print(missing_percent.sort_values(ascending=False).round(2))

# Количество уникальных значений
print("\nКоличество уникальных значений:")

print(df.nunique())

# Анализ типов значений в столбце price
print("\nТипы значений price:")

print(df["price"].map(type).value_counts())

# Пробуем преобразовать цену в число
numeric_price = pd.to_numeric(df["price"], errors="coerce")

# Находим нечисловые значения
invalid_prices = df["price"].notna() & numeric_price.isna()

print("\nКоличество нечисловых цен:")
print(invalid_prices.sum())

print("\nПримеры нечисловых цен:")
print(df.loc[invalid_prices, "price"].value_counts().head(20))

# Статистика числовых цен
print("\nСтатистика цен:")
print(numeric_price.describe())

# Статистика пробега
print("\nСтатистика пробега:")
print(df["odometer"].describe())

# Статистика года выпуска
print("\nСтатистика года выпуска:")
print(df["year"].describe())



# Создаем отдельную таблицу для анализа
analysis = df.copy()

# Преобразуем цену в числовой формат
analysis["price"] = numeric_price

# Столбцы для отображения
display_columns = [
    "manufacturer",
    "model",
    "year",
    "price",
    "odometer"
]

# Самые дорогие автомобили
print("\n20 самых дорогих автомобилей:")

print(
    analysis.nlargest(20, "price")
    [display_columns]
    .to_string(index=False)
)

# Самые дешевые автомобили
print("\n20 самых дешевых автомобилей:")

print(
    analysis.nsmallest(20, "price")
    [display_columns]
    .to_string(index=False)
)

# Автомобили с максимальным пробегом
print("\n20 автомобилей с максимальным пробегом:")

print(
    analysis.nlargest(20, "odometer")
    [display_columns]
    .to_string(index=False)
)

# Количество аномальных значений цены
print("\nАнализ диапазонов цен:")

for limit in [0, 100, 500, 1000]:
    count = (analysis["price"] <= limit).sum()
    print(f"Цена <= ${limit}: {count}")

for limit in [50000, 100000, 200000, 500000, 1000000]:
    count = (analysis["price"] > limit).sum()
    print(f"Цена > ${limit}: {count}")

# Анализ аномального пробега
print("\nАнализ пробега:")

for limit in [300000, 500000, 1000000]:
    count = (analysis["odometer"] > limit).sum()
    print(f"Пробег > {limit} миль: {count}")

# Анализ года выпуска
print("\nАнализ года выпуска:")

for limit in [1950, 1980, 1990, 2000]:
    count = (analysis["year"] < limit).sum()
    print(f"Год выпуска < {limit}: {count}")

# Диапазон дат публикации
dates = pd.to_datetime(
    analysis["posting_date"],
    errors="coerce",
    utc=True
)

print("\nДиапазон дат публикации:")
print(f"Первая дата: {dates.min()}")
print(f"Последняя дата: {dates.max()}")
print(f"Некорректных дат: {dates.isna().sum()}")

# Количество полностью заполненных строк
print("\nСтрок без пропущенных значений:")
print(len(df.dropna()))

