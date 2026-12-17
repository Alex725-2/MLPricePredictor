# ASP.NET Core Web API

Сервис на .NET 8 предоставляет HTTP-интерфейс для будущего клиента. Прогнозы, нормализация категорий, контроль моделей и аналитика остаются в [FastAPI](ml-api.md). Приложение .NET проверяет входные данные и ответ прогнозирования, добавляет идентификатор корреляции, ведёт историю и преобразует ошибки в ProblemDetails. Собственных ML-алгоритмов и доступа к CSV в нём нет.

## Решение

Откройте [MLPricePredictor.sln](../MLPricePredictor.sln). Файл global.json выбирает установленный SDK ветки 8.0 с политикой latestFeature. Проекты используют net8.0, nullable reference types и неявные импорты.

| Проект | Ответственность |
| --- | --- |
| backend/MLPricePredictor.Api | Контроллеры состояния, аналитики, прогнозов и истории, DI, конфигурация, Swagger, CORS и обработка ошибок |
| backend/MLPricePredictor.Application | DTO, модели истории, интерфейс IPredictionHistoryRepository |
| backend/MLPricePredictor.Infrastructure | Типизированный MlClient через IHttpClientFactory, очередь MemoryHistory |
| tests/MLPricePredictor.Api.Tests | xUnit и WebApplicationFactory с подменой HttpMessageHandler без внешних серверов |

Внешние пакеты API — Swashbuckle.AspNetCore 6.9.0. Для тестов используются Microsoft.AspNetCore.Mvc.Testing 8.0.34, Microsoft.NET.Test.Sdk 17.12.0, xunit 2.9.2 и xunit.runner.visualstudio 2.8.2.

## Локальный запуск

В первом окне PowerShell из корня проекта запустите [Python-сервис](ml-api.md). Для него нужны существующее виртуальное окружение и доверенные локальные файлы моделей.

```powershell
$env:TEMP = $env:TMP = Join-Path $PWD '.tmp'
$env:OPENBLAS_NUM_THREADS = '1'
$env:PYTHONIOENCODING = 'utf-8'
.\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir ml-api --host 127.0.0.1 --port 8000
```

Во втором окне PowerShell из того же каталога выполните

```powershell
Invoke-RestMethod http://127.0.0.1:8000/ready
$env:TEMP = $env:TMP = Join-Path $PWD '.tmp'
$env:DOTNET_CLI_HOME = Join-Path $PWD '.tmp/dotnet'
$env:NUGET_PACKAGES = Join-Path $PWD '.tmp/packages'
$env:NUGET_HTTP_CACHE_PATH = Join-Path $PWD '.tmp/http'
dotnet restore MLPricePredictor.sln
dotnet build MLPricePredictor.sln --no-restore
dotnet test MLPricePredictor.sln --no-build
dotnet run --project backend/MLPricePredictor.Api --launch-profile MLPricePredictor.Api
```

Для сборки и тестов FastAPI не требуется. После запуска откройте [Swagger UI](http://127.0.0.1:5000/swagger/index.html) и проверьте [готовность](http://127.0.0.1:5000/ready). В консоли Ctrl+C завершает соответствующий процесс.

### Visual Studio 2022

1. Установите рабочую нагрузку «ASP.NET и разработка веб-приложений» с поддержкой .NET 8, если её ещё нет. Нужна версия Visual Studio 2022, совместимая с установленной веткой SDK 8.0.
2. Запустите FastAPI в отдельном терминале и дождитесь ответа `{"status":"ready"}` на порту 8000.
3. Откройте MLPricePredictor.sln. В обозревателе решений выберите MLPricePredictor.Api и назначьте запускаемым проектом.
4. Выберите профиль проекта MLPricePredictor.Api из Properties/launchSettings.json. Нажмите F5. Профиль задаёт Development, порт 5000 и запуск браузера на /swagger.
5. В Swagger проверьте GET /ready и POST /api/v1/predict. Shift+F5 завершает .NET API. Запущенный отдельно FastAPI продолжает работу.

## Настройки

| Ключ appsettings.json | Значение | Назначение |
| --- | --- | --- |
| FastApi:BaseUrl | http://127.0.0.1:8000/ | Базовый URL Python-сервиса с завершающим слешем |
| FastApi:TimeoutSeconds | 15 | Положительный тайм-аут каждого исходящего HTTP-запроса в секундах |
| History:Capacity | 1000 | Максимум автомобилей в памяти одного процесса |

Переопределение через переменные окружения, например `$env:FastApi__TimeoutSeconds = '30'`. После изменения настроек перезапустите процесс. CORS разрешает только http://localhost:5173, методы GET и POST, заголовки Content-Type и X-Correlation-ID. Swagger и его спецификация /swagger/v1/swagger.json включены только в Development.

## Контракт

| Метод | Путь | Результат |
| --- | --- | --- |
| GET | /health | Доступность процесса .NET независимо от FastAPI |
| GET | /ready | Проверка /ready в FastAPI, при недоступности HTTP 503 |
| GET | /api/v1/models | Четыре модели, их версии, назначение и доступность |
| GET | /api/v1/features | Порядок, типы и ограничения признаков |
| POST | /api/v1/predict | Один автомобиль и четыре оценки |
| POST | /api/v1/predict/batch | Массив vehicles от 1 до 100 автомобилей, results в том же порядке |
| GET | /api/v1/metrics | Исторические метрики Train, Validation, Test и сравнение |
| GET | /api/v1/analytics | Агрегаты, распределения ошибок и точки Actual vs Predicted |
| GET | /api/v1/feature-importance | Важность признаков и пояснение методов |
| GET | /api/v1/training-history | История CatBoost и параметры обучения |
| GET | /api/v1/examples | Шесть демонстрационных примеров |
| GET | /api/v1/history?page=1&page_size=20 | Страница истории, новые записи первыми |
| GET | /api/v1/history/{id} | Одна запись по её UUID |

JSON использует snake_case. Обязательны целый year от 1990 до 2027, числовой odometer от 1 до 500 000 миль, непустые manufacturer и model. Границы включены. Длина категорий ограничена 128 символами. Необязательные значения можно опустить или передать как null. FastAPI нормализует их и заменяет пропуски на unknown. Лишние поля и числовые строки запрещены.

Перед каждым прогнозом выполняется GET каталога моделей, поскольку в самом ответе есть версия только основной модели. Затем выполняется один POST, в том числе для всего пакета. Исходящие запросы используют асинхронный HttpClient, CancellationToken исходного запроса и не повторяются автоматически. Лимит времени применяется отдельно к каталогу и прогнозу. Версии трёх joblib-моделей относятся к моменту чтения каталога. Эти два вызова не образуют атомарную операцию при замене сервиса.

### Пример POST /api/v1/predict из реальной проверки

```json
{
  "year": 2015,
  "odometer": 145400,
  "manufacturer": "toyota",
  "model": "camry",
  "condition": "excellent",
  "cylinders": "4 cylinders",
  "fuel": "gas",
  "transmission": "automatic",
  "drive": "fwd",
  "type": "sedan",
  "paint_color": "black",
  "title_status": "clean",
  "state": "ca"
}
```

Ответ HTTP 200

```json
{
  "features": {
    "year": 2015,
    "odometer": 145400,
    "manufacturer": "toyota",
    "model": "camry",
    "condition": "excellent",
    "cylinders": "4 cylinders",
    "fuel": "gas",
    "transmission": "automatic",
    "drive": "fwd",
    "type": "sedan",
    "paint_color": "black",
    "title_status": "clean",
    "state": "ca"
  },
  "predictions": [
    {
      "model_id": "dummy_regressor",
      "model_name": "DummyRegressor",
      "raw_prediction_usd": 12990,
      "prediction_usd": 12990,
      "is_primary": false,
      "is_valid": true,
      "warning": null
    },
    {
      "model_id": "linear_regression",
      "model_name": "Linear Regression",
      "raw_prediction_usd": 10435.447546606601,
      "prediction_usd": 10435.447546606601,
      "is_primary": false,
      "is_valid": true,
      "warning": null
    },
    {
      "model_id": "random_forest",
      "model_name": "Random Forest",
      "raw_prediction_usd": 10023.985190625064,
      "prediction_usd": 10023.985190625064,
      "is_primary": false,
      "is_valid": true,
      "warning": null
    },
    {
      "model_id": "catboost",
      "model_name": "CatBoost",
      "raw_prediction_usd": 9743.992735605545,
      "prediction_usd": 9743.992735605545,
      "is_primary": true,
      "is_valid": true,
      "warning": null
    }
  ],
  "warnings": [],
  "request_id": "ab0b74e7-73da-42f1-9007-dbd6083c1a0a",
  "api_version": "1.0.0",
  "model_version": "1.0.0",
  "currency": "USD",
  "primary_model": "catboost",
  "prediction_ms": 86.06200000031095,
  "limitations": [
    "Цена объявления в США, не гарантия стоимости сделки.",
    "Ошибки на выборке не задают интервал для отдельного автомобиля."
  ]
}
```

Для пакета подайте объект с полем vehicles. Например

```json
{"vehicles":[{"year":2015,"odometer":145400,"manufacturer":"toyota","model":"camry"}]}
```

Сокращённый пример оставляет часть категорий неизвестной, поэтому результат может отличаться. Значения raw_prediction_usd и prediction_usd не округляются. При неположительном исходном прогнозе сохраняется raw_prediction_usd, цена равна null, is_valid равен false. Клиенту следует показать warning. Основная модель всегда CatBoost. Сервис не подставляет прогноз другой модели. Значения оценивают цену объявления в США и не гарантируют стоимость продажи.

## История и ошибки

**История хранится в памяти и полностью теряется при перезапуске.** Она общая для всех клиентов процесса, без пользовательской изоляции и авторизации. Не публикуйте сервис в открытом доступе. PostgreSQL не подключён.

Для каждого автомобиля сохраняется отдельный id, общий для пакета request_id FastAPI, batch_index с нуля, created_utc, нормализованные признаки, четыре прогноза, версии и предупреждения. Запись пакета выполняется под одной блокировкой после проверки всех результатов. При превышении лимита вытесняются старейшие элементы. Если ёмкость меньше пакета, сохраняется его конец. Пагинация начинается с 1, page_size от 1 до 100. Ответ содержит page, page_size, total и items. При новых запросах позиции записей могут смещаться. Для поиска по ID используйте id из items.

X-Correlation-ID принимает UUID или генерируется сервером. Он возвращается в заголовке, передаётся в FastAPI и связывает JSON-логи .NET с request_id прогноза. У FastAPI собственный идентификатор. В журнале .NET указаны путь, статус и время запроса. Ответы об ошибках не раскрывают внутренние исключения.

| Код | Причина |
| --- | --- |
| 404 | Запись отсутствует или вытеснена |
| 422 | Ошибка валидации запроса или отклонение данных в FastAPI |
| 500 | Внутренняя ошибка .NET |
| 502 | Ошибка FastAPI, некорректный JSON или несогласованный ответ прогнозирования |
| 503 | Нет соединения с FastAPI или сервис не готов |
| 504 | Тайм-аут вызова FastAPI |

Пример проверки истории в PowerShell

```powershell
$page = Invoke-RestMethod 'http://127.0.0.1:5000/api/v1/history?page=1&page_size=20'
if ($page.items.Count) {
    Invoke-RestMethod "http://127.0.0.1:5000/api/v1/history/$($page.items[0].id)"
}
```

## Результаты проверки

[Отчёт](backend_api_report.json) фиксирует реальный запуск Kestrel и Uvicorn на портах 5000 и 8000. Все 24 значения шести автомобилей совпали с ранее сохранёнными прогнозами в пределах абсолютного допуска 0,000001 USD и относительного 10⁻⁹. Допуск учитывает вычисления с плавающей точкой и значительно меньше цента. Наибольшее отклонение составило 9,095 × 10⁻¹³ USD. Проверены равенство JSON аналитических методов, семь записей истории после одиночного и пакетного вызовов, выборка по ID, пагинация и работа без FastAPI. Время одиночного HTTP-запроса составило 147,011 мс, пакета из шести машин — 107,359 мс. Это разовые локальные замеры, включая чтение каталога и накладные расходы первого вызова. Нагрузочный тест не проводился.
