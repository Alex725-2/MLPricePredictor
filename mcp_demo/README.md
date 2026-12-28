# MCP Explorer и AI Agent

Откройте `/mcp`, чтобы проверить соединение, посмотреть реальные схемы и вручную выполнить вызов. Страница показывает отправленные аргументы, результат, длительность и ошибку. На `/agent` можно задать вопрос по-русски или по-английски. История хранится в текущей вкладке. Трасса показывает наблюдаемые вызовы MCP и их результаты.

В AI Agent можно выбрать демонстрационный запрос и увидеть описание ожидаемого поведения перед отправкой. Ответы поддерживают заголовки, выделение, обычные списки, код, таблицы и ссылки HTTP(S). HTML отображается как текст. Режим агента и фактические вызовы MCP подписаны отдельно.

## Архитектура

```mermaid
flowchart LR
    UI[React] --> API[ASP.NET Core]
    API --> G[Шлюз Agent API 8765]
    G --> C[MCP Client]
    C -->|Streamable HTTP, JSON-RPC| M[MCP Server 8010]
    G --> O[Ollama 11434]
    M --> ML[ML API 8000]
    M --> R[RagService 8001]
    R --> Q[Qdrant 6333]
    R --> O
```

Explorer получает список через `tools/list` и выполняет вызовы через `tools/call`. Агент после инициализации получает тот же список, передаёт модели описания и схемы, вызывает выбранные инструменты через MCP и передаёт модели их фактические результаты. На каждом ходе агент ограничен четырьмя вызовами и общим временем 600 секунд. Схемы доступны в MCP-сессии и через браузерный шлюз. Порты Python-сервисов привязаны к loopback. Браузер работает с маршрутами ASP.NET на своём origin.

Для снижения задержки агент подбирает схемы по темам сообщения и недавней истории, при отсутствии совпадений показывает общий каталог. Простое приветствие передаётся модели без схем. Модель выбирает действие и формирует ответ. В её контекст попадают недавняя история и компактные представления результатов. Полные фактические результаты остаются в трассе. При тематическом отборе модель видит только выбранные схемы, поэтому для сложного запроса полезно явно назвать нужные предметные области.

Страница агента запрашивает `Accept: application/x-ndjson` у `POST /api/v1/mcp/chat`. Каждая строка содержит JSON-объект. `progress` сообщает о раунде модели, запуске и завершении инструмента или подготовке итога. `heartbeat` поддерживает соединение во время ожидания. Поток заканчивается `result` с тем же объектом, что возвращает обычный JSON-маршрут, либо `error` при ошибке после начала передачи. Данные прогресса содержат только технические поля. Кнопка отмены закрывает запрос, освобождает слот агента и оставляет введённый текст для повторной отправки.

| Инструмент | Вход | Реальный результат |
|---|---|---|
| `predict_car_price` | `year` 1990–2027, `odometer` 1–500000 миль, `manufacturer`, `model`. Опционально `condition`, `cylinders`, `fuel`, `transmission`, `drive`, `type`, `paint_color`, `title_status`, `state` | `POST /api/v1/predict`. Прогнозы в USD по доступным моделям и ограничения интерпретации |
| `get_model_metrics` | Пустой объект | `GET /api/v1/metrics`. Метрики, объём выборок, основная модель и основание её выбора |
| `compare_models` | Пустой объект | Тот же отчёт. Опубликованное сравнение, включая порядок по test MAE |
| `get_dataset_statistics` | Пустой объект | `GET /api/v1/analytics`. Поле `dataset` с агрегированной статистикой |
| `search_knowledge` | `question` 1–4000 символов, опционально `language` (`ru` или `en`) | `POST /api/v1/diagnostics/query` RagService. До пяти найденных фрагментов с идентификаторами и доступными метаданными, а также до пяти источников. Маршрут выполняет поиск и генерацию. Массив источников может быть пуст даже при найденных фрагментах |

## Карта исходного кода

| Компонент | Путь от корня репозитория |
|---|---|
| MCP Explorer, AI Agent в браузере | [frontend/src/Mcp.tsx](../frontend/src/Mcp.tsx) |
| HTTP-клиент браузера и чтение NDJSON | [frontend/src/mcpApi.ts](../frontend/src/mcpApi.ts) |
| Маршруты ASP.NET Core | [backend/MLPricePredictor.Api/McpRoutes.cs](../backend/MLPricePredictor.Api/McpRoutes.cs) |
| Python-шлюз и события прогресса | [mcp_demo/gateway.py](gateway.py) |
| AI Agent и запросы к Ollama | [mcp_demo/agent.py](agent.py) |
| MCP Client и проверка аргументов | [mcp_demo/client.py](client.py) |
| MCP Server, схемы инструментов и вызовы ML API и RagService | [mcp_demo/server.py](server.py) |

Все пять функций зарегистрированы декоратором `@mcp.tool()` в `mcp_demo/server.py`. Декоратор находится сразу перед реализацией каждой функции.

| Инструмент | Регистрация и реализация |
|---|---|
| `predict_car_price` | [mcp_demo/server.py, строка 61](server.py#L61) |
| `get_model_metrics` | [mcp_demo/server.py, строка 76](server.py#L76) |
| `compare_models` | [mcp_demo/server.py, строка 83](server.py#L83) |
| `get_dataset_statistics` | [mcp_demo/server.py, строка 95](server.py#L95) |
| `search_knowledge` | [mcp_demo/server.py, строка 102](server.py#L102) |

## Локальный запуск

Команды ниже рассчитаны на PowerShell. Каждый сервис запускайте в своём терминале. MVP использует существующую Ollama, `qwen3:4b-instruct`, `bge-m3`, обученные модели проекта и уже подготовленный индекс знаний.

Поднимите ML API из каталога, где находятся существующие модели и отчёты.

```powershell
Set-Location E:\Pets\MLPricePredictor
.\.venv\Scripts\python.exe -B -m uvicorn app.main:app --app-dir ml-api --host 127.0.0.1 --port 8000
```

Для данной контрольной точки тестовые копии Qdrant и SQLite подготовлены на `E:\Pets\.mlprice-mcp-runtime`. Если этого каталога нет, используйте локальный комплект Qdrant с конфигурацией для существующей коллекции и копию данных RagService. Qdrant должен прослушивать `127.0.0.1:6333`. Настройки исходного приложения описаны в `C:\RagService\README.md`. Загрузка документов и переиндексация для готовой копии не требуются.

```powershell
Set-Location E:\Pets\.mlprice-mcp-runtime\qdrant
& C:\Qdrant\qdrant.exe --config-path .\config.yaml
```

```powershell
Set-Location C:\RagService
$env:RAG_DATA_DIR = 'E:\Pets\.mlprice-mcp-runtime\rag'
$env:RAG_QDRANT_URL = 'http://127.0.0.1:6333'
$env:RAG_OLLAMA_URL = 'http://127.0.0.1:11434'
$env:RAG_INTERNAL_TOKEN = ''
.\.venv\Scripts\python.exe -B -m uvicorn app.main:app --host 127.0.0.1 --port 8001
```

Проверьте `/health` ML API, `/readyz` Qdrant и `/ready` RagService. Пустой служебный токен оставляет административные операции закрытыми.

Из корня feature-клона создайте отдельное окружение Python 3.12.10, если его ещё нет. Команда использует интерпретатор существующего проекта как основу.

```powershell
Set-Location C:\AI-agents\MLPricePredictor-MCP
& E:\Pets\MLPricePredictor\.venv\Scripts\python.exe -m venv .venv
.\.venv\Scripts\python.exe -m pip install --no-cache-dir --index-url https://pypi.org/simple -r mcp_demo/requirements.txt
```

В отдельных терминалах из корня feature-клона запустите следующие команды.

```powershell
.\.venv\Scripts\python.exe -B -m uvicorn mcp_demo.server:app --host 127.0.0.1 --port 8010 --limit-concurrency 24
```

```powershell
.\.venv\Scripts\python.exe -B -m uvicorn mcp_demo.gateway:app --host 127.0.0.1 --port 8765 --limit-concurrency 16
```

На машине команды MCP SDK уже установлен через `pip --target` в `C:\AI-agents\.mcp-deps`. Для этого способа запуска используйте исходный Python 3.12 и подключайте каталог через `site.addsitedir`, чтобы на Windows обработался файл `pywin32.pth`. Пример для MCP Server. Для шлюза замените модуль и порт на `mcp_demo.gateway:app` и `8765`, а лимит на 16.

```powershell
& E:\Pets\MLPricePredictor\.venv\Scripts\python.exe -B -c "import site; site.addsitedir(r'C:\AI-agents\.mcp-deps'); import uvicorn; uvicorn.run('mcp_demo.server:app', host='127.0.0.1', port=8010, limit_concurrency=24)"
```

Запустите ASP.NET Core из корня feature-клона.

```powershell
$env:ASPNETCORE_ENVIRONMENT = 'Development'
$env:DOTNET_GENERATE_ASPNET_CERTIFICATE = 'false'
$env:Mcp__Enabled = 'true'
$env:Mcp__GatewayUrl = 'http://127.0.0.1:8765'
$env:FastApi__BaseUrl = 'http://127.0.0.1:8000/'
$env:Rag__BaseUrl = 'http://127.0.0.1:8001'
dotnet run --project backend/MLPricePredictor.Api --no-launch-profile -- --urls http://127.0.0.1:5000
```

Для React из `frontend` выполните `npm.cmd ci` и `npm.cmd run dev`. По умолчанию Vite на `http://localhost:5173` проксирует запросы к ASP.NET на `http://127.0.0.1:5000`. Проверка цепочки через ASP.NET доступна запросом `GET http://127.0.0.1:5000/api/v1/mcp/tools`. Он возвращает согласованную версию MCP и список схем. Остановка каждого процесса выполняется через Ctrl+C в его терминале.

## Конфигурация

| Переменная | Значение по умолчанию и назначение |
|---|---|
| `ML_API_URL` | `http://127.0.0.1:8000`, ML API для MCP Server |
| `RAG_API_URL` | `http://127.0.0.1:8001`, RagService для MCP Server |
| `MCP_URL` | `http://127.0.0.1:8010/mcp`, Streamable HTTP для клиента шлюза |
| `OLLAMA_URL` | `http://127.0.0.1:11434`, адрес Ollama для агента |
| `OLLAMA_MODEL` | `qwen3:4b-instruct`, модель агента |
| `OLLAMA_TOOL_MODE` | `native` по умолчанию. Значение `json` включает отдельно маркируемый резервный режим с проверкой структурированного ответа по JSON Schema |
| `Mcp__Enabled` | По умолчанию выключено. Маршруты доступны при включении в Development с loopback |
| `Mcp__GatewayUrl` | `http://127.0.0.1:8765`, loopback-адрес шлюза в ASP.NET |
| `BACKEND_URL` | `http://127.0.0.1:5000`, адрес ASP.NET для прокси Vite |

## Внешний MCP-клиент

Создайте подключение с транспортом **Streamable HTTP**, URL `http://127.0.0.1:8010/mcp`. Ниже пример для клиента на официальном SDK v1.30.0. Контекстные менеджеры закрывают сессию при выходе. Подключаться к ML API и RagService клиенту не требуется.

```python
import asyncio
from datetime import timedelta

from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


async def main():
    async with streamable_http_client("http://127.0.0.1:8010/mcp") as (read, write, _):
        async with ClientSession(read, write) as session:
            initialized = await session.initialize()
            print(initialized.protocolVersion)
            for tool in (await session.list_tools()).tools:
                print(tool.name, tool.inputSchema)
            result = await session.call_tool(
                "compare_models", {}, read_timeout_seconds=timedelta(seconds=30)
            )
            print(result.isError, result.structuredContent if not result.isError else result.content)


asyncio.run(main())
```

[Руководство SDK v1.30.0](https://github.com/modelcontextprotocol/python-sdk/tree/v1.30.0)

## Демонстрация и проверки

- В Explorer вызовите `predict_car_price` с `manufacturer=toyota`, `model=camry`, `year=2018`, `odometer=75000`. Затем уберите пробег и проверьте сообщение валидации.
- В агенте спросите «Сравни обученные модели по test MAE и укажи точное количество строк в датасете». Eval проверяет `compare_models`, затем `get_dataset_statistics` на отдельных шагах модели (`model_turn`), и сверяет итог с реальным размером датасета.
- Попросите оценить Toyota Camry 2018 года без пробега. Ожидается уточнение. Для простого приветствия вызовы инструментов не требуются.
- Вызовите `search_knowledge` с русскоязычным вопросом о CatBoost и проверьте метаданные возвращённых фрагментов. Для поиска важны содержимое индекса и скорость обоих запросов Ollama.

Автоматизированные проверки из корня feature-клона.

```powershell
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -p 'test_mcp_*.py'
$env:MCP_TEST_LIVE = '1'
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -p 'test_mcp_protocol.py'
$env:MCP_TEST_RAG = '1'
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -p 'test_mcp_protocol.py'
.\.venv\Scripts\python.exe -B tests/mcp_evals.py multi
.\.venv\Scripts\python.exe -B tests/mcp_evals.py prediction missing no-tool
dotnet test MLPricePredictor.sln
```

Первый прогон использует заглушки, второй проверяет реальный MCP и ML API, третий включает RagService. Evals обращаются к реальной модели через шлюз. Для eval через ASP.NET укажите `--url http://127.0.0.1:5000/api/v1/mcp/chat`. Для проверки JSON-режима запустите шлюз с `OLLAMA_TOOL_MODE=json` и передайте eval `--mode json_fallback`.

Для сквозной проверки того же маршрута через Vite используйте `--stream --url http://127.0.0.1:5173/api/v1/mcp/chat multi`. Eval записывает момент получения прогресса, фактические шаги и номер раунда модели для каждого вызова. Поля Ollama `*_duration` указаны в наносекундах, `wall_ms` и `received_ms` в миллисекундах.

Из `frontend` выполните `npm.cmd run build` и `npm.cmd test -- --maxWorkers=1 --testTimeout=20000`. Для проверки React с реальным HTTP запустите Vite и ASP.NET, задайте `$env:MCP_UI_LIVE = '1'` и выполните `npm.cmd test -- tests/mcp.live.test.tsx`. Этот тест использует jsdom и проверяет цепочку до реальных метрик ML. Вызов модели из браузера проверяется отдельно.

Агент отводит до 240 секунд на отдельный запрос модели, ограничивает генерацию 96 токенами за запрос и просит Ollama держать модель загруженной 15 минут. Оборванная лимитом генерации реплика отмечается ошибкой. Нативный режим включён по умолчанию. Резервный режим задаётся явно при старте шлюза и возвращает `mode=json_fallback`. Оба режима вызывают инструменты через MCP. Для проверки чисел используйте структурированный результат в трассе. Результаты приведены в [контрольной точке](../CHECKPOINT.md) и [замерах Ollama](PERFORMANCE.md).

## Будущее развёртывание и откат

Подготовленный профиль закрытого пилота Fornex, условия допуска, проверки и откат описаны в [инструкции выпуска MCP](../docs/mcp-fornex-release.md). Переход на единый локальный каталог описан в [плане консолидации](../docs/local-consolidation.md).

Текущая конфигурация предназначена для локальной демонстрации. До отдельного согласования публикации оставьте привязку MCP, Agent, Ollama и Qdrant к внутреннему контуру. Для первого прогона на VPS запланируйте закрытый стенд. Проверьте стоимость одновременного размещения Ollama, индекса Qdrant и четырёх ML-моделей по памяти и CPU. Начните с одного процесса агента и одного активного чата. Внешний MCP-клиент подключайте через доверенный туннель к loopback. Для публичного доступа потребуется отдельный шлюз с TLS, аутентификацией, авторизацией, ограничениями тела, частоты и числа сессий, квотами на генерацию и проверенным демонстрационным RAG-корпусом. Найденный текст может содержать инструкции, влияющие на ответ модели, а техническая трасса может включать введённые пользователем значения. Не включайте такой текст в журналы доступа.

Перед пилотом сохраните версии работающих образов и конфигурацию маршрутов. При откате выключите маршруты MCP, верните предыдущие версии backend и frontend, остановите только новые сервисы и подтвердите здоровье существующего ML API и RagService. Данные и индекс не входят в миграцию локального MVP. Контейнерную сборку и развёртывание на VPS в этой сессии не проверяли.

Для будущей проверки контейнеров подготовлены [Dockerfile](../deploy/mcp.Dockerfile) и [дополнение Compose](../deploy/compose.mcp.yaml). Дополнение рассчитано на собственную сборку из `deploy/compose.yaml` и профиль `mcp-demo`. Сервисы `mcp` и `mcp-agent` работают на loopback общего сетевого пространства с `backend`. Адреса доступных из этого пространства RagService и Ollama задаются через `MCP_RAG_URL` и `MCP_OLLAMA_URL`, модель через `MCP_OLLAMA_MODEL`. Профиль предназначен для внутренней проверки протокола. Маршруты браузера в Production остаются выключенными.
