import { useEffect, useRef, useState } from 'react'
import type { ChangeEvent, FormEvent } from 'react'
import { mcpApi } from './mcpApi'
import type { ChatProgress, ChatResult, Schema, Step, Tool, ToolRequest, Turn } from './mcpApi'
import { Empty, Notice, Panel, names } from './ui'
import { AgentMarkdown } from './AgentMarkdown'
import './mcp.css'

const demos = [
  ['Простой вопрос', 'Какого цвета апельсин?', 'Модель отвечает без обращения к MCP.'],
  ['Один инструмент', 'Узнай точное число строк в датасете через инструмент статистики. Ответь коротко.', 'Модель запрашивает статистику датасета одним вызовом.'],
  ['Два инструмента', 'Сначала сравни обученные модели по test MAE. Только после результата узнай число строк в датасете. Вызови эти два инструмента раздельно, затем коротко сообщи лидера и точное число строк.', 'Модель сравнивает модели, затем отдельным вызовом получает размер датасета.'],
  ['Прогноз цены', 'Оцени стоимость Toyota Camry 2018 года с пробегом 75 000 миль.', 'Модель передаёт параметры автомобиля инструменту прогноза.'],
  ['Не указан пробег', 'Оцени стоимость Toyota Camry 2018 года. Я не указал пробег. Не предполагай его.', 'Модель запрашивает обязательный пробег перед прогнозом.'],
  ['Поиск в базе знаний', 'Найди в базе знаний, как измеряется качество прогнозов. Укажи источники.', 'Модель обращается к RagService через MCP и использует найденные материалы.'],
  ['Сравнение моделей', 'Сравни доступные модели по MAE на тестовой выборке.', 'Модель получает опубликованное сравнение по test MAE.'],
  ['Метрики', 'Покажи метрики моделей на тестовой выборке.', 'Модель запрашивает метрики обученных моделей.'],
  ['Датасет', 'Сколько строк в датасете и как он разделён?', 'Модель запрашивает размер датасета и сведения о выборках.'],
] as const

const toolDescriptions: Record<string, string> = {
  predict_car_price: 'Оценивает стоимость автомобиля в USD по марке, модели, году выпуска и пробегу.',
  get_model_metrics: 'Возвращает опубликованные метрики моделей и размеры обучающей, валидационной и тестовой выборок.',
  compare_models: 'Сравнивает обученные модели по test MAE и возвращает опубликованную информацию о выборе основной модели.',
  get_dataset_statistics: 'Возвращает размер датасета и агрегированные распределения по цене, пробегу, году и маркам.',
  search_knowledge: 'Ищет сведения в базе знаний через RagService и возвращает найденные фрагменты и доступные источники.',
}

function errorText(error: unknown) {
  return error instanceof Error ? error.message : 'Не удалось обработать запрос.'
}

function displayDuration(value: number) {
  return value >= 1_000 ? (value / 1_000).toLocaleString('ru-RU', { maximumFractionDigits: 2 }) + ' с'
    : Math.round(value).toLocaleString('ru-RU') + ' мс'
}

function Json({ label, value, open = false }: { label: string; value: unknown; open?: boolean }) {
  return <details open={open || undefined}>
    <summary>{label}</summary>
    <pre tabIndex={0}>{JSON.stringify(value, null, 2)}</pre>
  </details>
}

function StepResult({ step }: { step: Step }) {
  return <>
    <Json label="Параметры tools/call" value={{ name: step.name, arguments: step.arguments }} />
    <Json label={step.is_error ? 'Ответ MCP с ошибкой' : 'Ответ MCP'} value={step.result} />
  </>
}

function parameterSchema(schema: Schema) {
  return schema.anyOf?.find(item => item.type !== 'null') ?? schema
}

function ToolForm({ tool }: { tool: Tool }) {
  const request = useRef<AbortController | null>(null)
  const [values, setValues] = useState<Record<string, string>>({})
  const [sent, setSent] = useState<ToolRequest | null>(null)
  const [result, setResult] = useState<Step | null>(null)
  const [error, setError] = useState('')
  const [pending, setPending] = useState(false)
  const properties = Object.entries(tool.inputSchema.properties ?? {})
  const required = tool.inputSchema.required ?? []

  useEffect(() => () => request.current?.abort(), [])

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (pending) return
    setError('')
    setResult(null)
    setSent(null)
    const entries: [string, unknown][] = []
    for (const [name, schema] of properties) {
      const field = parameterSchema(schema)
      const value = values[name]?.trim()
      if (!value) {
        if (required.includes(name)) { setError('Заполните поле «' + (names[name] ?? name) + '».'); return }
        continue
      }
      if (field.type === 'number' || field.type === 'integer') {
        entries.push([name, Number(value)])
      } else if (field.type === 'string') {
        entries.push([name, value])
      } else {
        try {
          entries.push([name, JSON.parse(value)])
        } catch {
          setError('Проверьте JSON в поле «' + name + '».')
          return
        }
      }
    }
    const payload = { name: tool.name, arguments: Object.fromEntries(entries) }
    const controller = new AbortController()
    request.current = controller
    setSent(payload)
    setPending(true)
    try {
      setResult(await mcpApi.call(payload, controller.signal))
    } catch (failure) {
      if (!controller.signal.aborted) setError(errorText(failure))
    } finally {
      if (!controller.signal.aborted) setPending(false)
    }
  }

  return <>
    <p>{toolDescriptions[tool.name] ?? tool.description}</p>
    <Json label="JSON Schema входных параметров" value={tool.inputSchema} />
    <form className="mcp-form" onSubmit={submit}>
      {properties.length ? <div className="mcp-fields">
        {properties.map(([name, schema]) => {
          const field = parameterSchema(schema)
          const isRequired = required.includes(name)
          const isNumeric = field.type === 'number' || field.type === 'integer'
          const isText = field.type === 'string'
          const options = field.enum?.filter((value): value is string => typeof value === 'string')
          const control = {
            value: values[name] ?? '',
            required: isRequired,
            disabled: pending,
            onChange: (event: ChangeEvent<HTMLInputElement | HTMLSelectElement>) =>
              setValues(previous => ({ ...previous, [name]: event.target.value })),
          }
          return <label key={name}>
            {names[name] ?? name} {isRequired && <span>обязательное</span>}
            {options ? <select {...control}>
              <option value="">Не задано</option>
              {options.map(value => <option key={value} value={value}>{value}</option>)}
            </select> : <input {...control}
              type={isNumeric ? 'number' : 'text'}
              min={field.minimum} max={field.maximum}
              step={field.type === 'integer' ? 1 : 'any'}
              minLength={field.minLength} maxLength={field.maxLength}
              placeholder={typeof schema.default === 'string' ? schema.default : !isNumeric && !isText ? 'JSON' : undefined}
            />}
            {field.description && <small className="mcp-note">{field.description}</small>}
          </label>
        })}
      </div> : <p className="mcp-note">Входные параметры не требуются.</p>}
      <div className="mcp-toolbar">
        <button className="primary" type="submit" disabled={pending}>Вызвать инструмент</button>
        {pending && <button type="button" onClick={() => { request.current?.abort(); setPending(false); setError('Ожидание ответа отменено.') }}>Отменить ожидание</button>}
      </div>
    </form>
    {pending && <p role="status">Выполняется tools/call…</p>}
    {error && <Notice error={error} />}
    {sent && <Json label="Отправленные параметры tools/call" value={sent} />}
    {result && <>
      <p role="status">{result.is_error ? 'Ошибка инструмента' : 'Ответ получен'} · {displayDuration(result.duration_ms)}</p>
      <Json label="Фактический результат MCP" value={result.result} open />
    </>}
  </>
}

export function McpExplorer() {
  const [catalog, setCatalog] = useState<{ tools: Tool[]; protocol_version?: string }>()
  const [selected, setSelected] = useState('')
  const [error, setError] = useState('')
  const [revision, setRevision] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    mcpApi.tools(controller.signal)
      .then(data => {
        if (!Array.isArray(data.tools)) throw new Error('В ответе MCP отсутствует список инструментов.')
        setCatalog(data)
        setSelected(previous => data.tools.some(tool => tool.name === previous) ? previous : data.tools[0]?.name ?? '')
      })
      .catch(failure => { if (!controller.signal.aborted) setError(errorText(failure)) })
    return () => controller.abort()
  }, [revision])

  function refresh() {
    setCatalog(undefined)
    setError('')
    setRevision(previous => previous + 1)
  }

  const tool = catalog?.tools.find(item => item.name === selected)
  return <div className="mcp-page">
    <Panel title="Соединение MCP" action={<button onClick={refresh}>Обновить список</button>}>
      <p>MCP (Model Context Protocol) позволяет клиенту находить и вызывать инструменты сервера.
        Метод <code>tools/list</code> возвращает каталог. Для каждого инструмента JSON Schema описывает типы и обязательность параметров.
        Метод <code>tools/call</code> отправляет имя инструмента и аргументы и возвращает фактический результат.</p>
      <div className="mcp-toolbar" role="status">
        <i aria-hidden className={catalog ? 'online' : error ? 'offline' : ''} />
        {catalog ? 'Сервер доступен' : error ? 'Список инструментов недоступен' : 'Проверяем соединение…'}
        {catalog?.protocol_version && <span>Версия протокола MCP <code>{catalog.protocol_version}</code></span>}
      </div>
      <p className="mcp-note">Streamable HTTP · initialize → tools/list → tools/call</p>
      {error && <Notice error={error} />}
    </Panel>
    {catalog && <div className="mcp-explorer-grid">
      <Panel title="Инструменты">
        {catalog.tools.length ? <div className="mcp-tool-list">
          {catalog.tools.map(item => <button key={item.name} aria-pressed={item.name === selected}
            onClick={() => setSelected(item.name)}><code>{item.name}</code></button>)}
        </div> : <Empty>Сервер не объявил инструменты.</Empty>}
      </Panel>
      {tool && <Panel title={tool.name}><ToolForm key={tool.name} tool={tool} /></Panel>}
    </div>}
  </div>
}

type Exchange = { question: string; result: ChatResult }
let exchangesInTab: Exchange[] = []

function recentHistory(exchanges: Exchange[], message: string): Turn[] {
  const history: Turn[] = []
  const encoder = new TextEncoder()
  for (const { question, result } of exchanges.slice(-6).reverse()) {
    if (result.error || !result.answer.trim()) continue
    const extended: Turn[] = [
      { role: 'user', content: question },
      { role: 'assistant', content: result.answer.slice(0, 4_000) },
      ...history,
    ]
    if (encoder.encode(JSON.stringify({ message, history: extended })).byteLength > 60_000) break
    history.unshift(...extended.slice(0, 2))
  }
  return history
}

export function McpAgent() {
  const request = useRef<AbortController | null>(null)
  const input = useRef<HTMLTextAreaElement>(null)
  const [exchanges, setExchanges] = useState(exchangesInTab)
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')
  const [pending, setPending] = useState('')
  const [elapsed, setElapsed] = useState(0)
  const [events, setEvents] = useState<ChatProgress[]>([])

  useEffect(() => () => request.current?.abort(), [])
  useEffect(() => {
    if (!pending) return
    const started = performance.now()
    const timer = window.setInterval(() => setElapsed(performance.now() - started), 250)
    return () => window.clearInterval(timer)
  }, [pending])

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const question = message.trim()
    if (!question || pending) return
    const history = recentHistory(exchanges, question)
    const controller = new AbortController()
    request.current = controller
    setError('')
    setElapsed(0)
    setEvents([])
    setPending(question)
    try {
      const result = await mcpApi.chat(question, history, controller.signal, event => {
        if (!controller.signal.aborted) setEvents(previous => [...previous, event])
      })
      if (controller.signal.aborted) return
      exchangesInTab = [...exchanges, { question, result }].slice(-20)
      setExchanges(exchangesInTab)
      setMessage('')
    } catch (failure) {
      if (!controller.signal.aborted) setError(errorText(failure))
    } finally {
      if (!controller.signal.aborted) setPending('')
    }
  }

  function clear() {
    exchangesInTab = []
    setExchanges([])
    setError('')
    input.current?.focus()
  }

  return <div className="mcp-page">
    <Panel title="Об агенте">
      <p>AI Agent отвечает на вопросы о проекте с помощью Qwen3 4B Instruct. Модель сама решает, нужен ли инструмент.
        MCP Client передаёт выбранный вызов в MCP Server и возвращает модели результат.</p>
      <p>На простые вопросы модель может ответить без MCP. Для прогноза, метрик, статистики датасета и поиска
        в базе знаний агент обращается к соответствующим инструментам.</p>
      <p className="mcp-runtime"><strong>Локальный запуск на CPU.</strong> Ollama запускает модель без облачных LLM API.
        Из-за ограниченных вычислительных ресурсов сложные многошаговые запросы могут занимать около 6 минут или дольше.</p>
    </Panel>
    <Panel title="Диалог" action={<button disabled={!exchanges.length || Boolean(pending)} onClick={clear}>Очистить историю</button>}>
      <details className="mcp-examples" open>
        <summary>Примеры запросов</summary>
        <div className="mcp-demo-wrap" role="group" aria-label="Примеры запросов">
          {demos.map(([label, prompt, expectation], index) => <div key={label} className="mcp-demo">
            <button type="button" disabled={Boolean(pending)} aria-describedby={`mcp-demo-${index}`}
              onClick={() => { setMessage(prompt); input.current?.focus() }}>{label}</button>
            <small id={`mcp-demo-${index}`} className="mcp-note">{expectation}</small>
          </div>)}
        </div>
      </details>
      {!!exchanges.length && <ol className="mcp-thread" aria-label="История диалога">
        {exchanges.map(({ question, result }, index) => <li key={index}>
          <div className="mcp-message" data-role="user"><strong>Вы</strong><p>{question}</p></div>
          <div className="mcp-message" data-role="assistant">
            <strong>Агент</strong>
            {result.answer && <AgentMarkdown text={result.answer} />}
            {result.error && <Notice error={result.error} />}
            <p className="mcp-note">Режим агента · {result.mode === 'native' ? 'Нативный Tool Calling' :
              result.mode === 'json' || result.mode === 'fallback' || result.mode === 'json_fallback'
                ? 'Резервный режим JSON' : result.mode} · {displayDuration(result.duration_ms)}</p>
            {result.steps.length ? <ol aria-label="Вызовы MCP" className="mcp-steps">{result.steps.map((step, stepIndex) =>
              <li key={stepIndex}>
                <code>{step.name}</code> · {step.is_error ? 'Ошибка' : 'Ответ получен'} · {displayDuration(step.duration_ms)}
                <StepResult step={step} />
              </li>,
            )}</ol> : <p className="mcp-note">{result.answer ? 'Ответ без вызова MCP-инструментов' : 'Вызовов MCP-инструментов не было.'}</p>}
          </div>
        </li>)}
      </ol>}
      {pending && <div className="mcp-message">
        <p>Выполняется запрос: {pending} · {displayDuration(elapsed)}</p>
        <div role="status">
          {!events.length && <span>Подключение к агенту</span>}
          {events.map((event, index) => <div key={index}>
            {event.phase === 'model' && `Ожидание модели · раунд ${event.model_turn}`}
            {event.phase === 'tool' && `Выполняется MCP-инструмент ${event.name}`}
            {event.phase === 'tool_result' && (event.is_error ? `Ошибка инструмента ${event.name}` : `Получен результат ${event.name}`)}
            {event.phase === 'answer' && 'Подготавливается итоговый ответ'}
          </div>)}
        </div>
      </div>}
      {error && <Notice error={error} />}
      <form className="mcp-form" onSubmit={submit}>
        <label htmlFor="mcp-agent-message">Сообщение агенту</label>
        <textarea id="mcp-agent-message" ref={input} rows={3} maxLength={4000} required
          value={message} disabled={Boolean(pending)} onChange={event => setMessage(event.target.value)} />
        <div className="mcp-toolbar">
          <button className="primary" type="submit" disabled={!message.trim() || Boolean(pending)}>Отправить</button>
          {pending && <button type="button" onClick={() => { request.current?.abort(); setPending(''); setError('Ожидание ответа отменено.') }}>Отменить ожидание</button>}
        </div>
      </form>
    </Panel>
  </div>
}
