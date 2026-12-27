import { useEffect, useRef, useState, type FormEvent } from 'react'
import { ArrowRight, ArrowUpRight, Clock3, Download, FileText, LoaderCircle, Search, Send, Square, Workflow } from 'lucide-react'
import { useLoad } from './api'
import { Empty, Notice, Panel, Table, fmt } from './ui'
import {
  ragApi, originalUrl, problemMessage, type ChatResult, type Comparison, type Diagnostics,
  type Fragment, type Language, type Phase, type Question, type RagResult, type Source, type Turn,
} from './ragApi'
import './rag.css'

const phaseLabels: Record<Phase, string> = {
  queued: 'Ожидание в очереди',
  retrieving: 'Поиск по базе знаний',
  generating: 'Модель формирует ответ',
  completed: 'Обработка завершена',
  failed: 'Сервер завершил обработку с ошибкой',
}
const seconds = (ms: number) => fmt(ms / 1000, 2) + ' с'
const elapsed = (ms: number) => {
  const value = Math.floor(ms / 1000)
  return Math.floor(value / 60) + ':' + String(value % 60).padStart(2, '0')
}
const problemText = (error: unknown) => error instanceof Error ? error.message : 'Не удалось обработать запрос.'

type RequestState<T> = {
  busy: boolean
  phase?: Phase
  sawRetrieval?: boolean
  elapsedMs: number
  result?: T
  error?: string
  cancelled?: boolean
}

function useGeneration<T>() {
  const [state, set] = useState<RequestState<T>>({ busy: false, elapsedMs: 0 })
  const active = useRef<AbortController | null>(null)
  useEffect(() => () => active.current?.abort(), [])

  async function run(send: (id: string, signal: AbortSignal) => Promise<T>) {
    if (active.current) return
    const request = new AbortController()
    const id = crypto.randomUUID()
    active.current = request
    const started = performance.now()
    const time = () => performance.now() - started
    set({ busy: true, elapsedMs: 0 })
    let pollInFlight = false
    const poll = setInterval(async () => {
      if (request.signal.aborted || pollInFlight) return
      pollInFlight = true
      try {
        const { phase } = await ragApi.phase(id, request.signal)
        if (active.current === request && !request.signal.aborted) {
          set(previous => ({ ...previous, phase, sawRetrieval: previous.sawRetrieval || phase === 'retrieving' }))
        }
      } catch {
        // До постановки запроса в очередь сервер может вернуть 404.
        // Ошибку самой операции сообщает основной запрос.
      } finally {
        pollInFlight = false
      }
    }, 1400)
    const clock = setInterval(() => {
      if (active.current === request && !request.signal.aborted) {
        set(previous => ({ ...previous, elapsedMs: time() }))
      }
    }, 1000)
    const stopTimers = () => {
      clearInterval(poll)
      clearInterval(clock)
    }
    request.signal.addEventListener('abort', stopTimers, { once: true })
    try {
      const result = await send(id, request.signal)
      if (request.signal.aborted || active.current !== request) return
      set({ busy: false, elapsedMs: time(), result })
      return result
    } catch (error) {
      if (request.signal.aborted || active.current !== request) return
      set({ busy: false, elapsedMs: time(), error: problemText(error) })
    } finally {
      stopTimers()
      request.signal.removeEventListener('abort', stopTimers)
      request.abort()
      if (active.current === request) active.current = null
    }
  }

  function cancel() {
    const request = active.current
    if (!request) return
    request.abort()
    active.current = null
    set(previous => ({ busy: false, elapsedMs: previous.elapsedMs, cancelled: true }))
  }

  return { state, run, cancel }
}

function QuestionForm({
  onSubmit, busy, onCancel, action, cpuHint,
}: {
  onSubmit: (question: Question) => Promise<unknown>
  busy: boolean
  onCancel: () => void
  action: string
  cpuHint: string
}) {
  const [question, setQuestion] = useState('')
  const [language, setLanguage] = useState<Language | ''>('')
  const input = useRef<HTMLTextAreaElement>(null)

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const text = question.trim()
    if (!text || busy) return
    const result = await onSubmit({ question: text, ...(language ? { language } : {}) })
    if (result !== undefined) setQuestion('')
  }

  return <form className="rag-form" onSubmit={submit}>
    <label htmlFor="rag-question">Вопрос</label>
    <textarea id="rag-question" ref={input} rows={3} value={question} onChange={event => setQuestion(event.target.value)}
      maxLength={4000} required disabled={busy} placeholder="Введите вопрос" />
    <div className="rag-controls">
      <label className="rag-language">Язык ответа
        <select value={language} onChange={event => setLanguage(event.target.value as Language | '')} disabled={busy}>
          <option value="">Автоматически</option>
          <option value="ru">Русский</option>
          <option value="en">English</option>
        </select>
      </label>
      <div className="actions">
        <button type="submit" className="primary" disabled={busy || !question.trim()}><Send />{action}</button>
        {busy && <button type="button" onClick={() => { onCancel(); requestAnimationFrame(() => input.current?.focus()) }}><Square />Отменить запрос</button>}
      </div>
    </div>
    <p className="rag-hint">{cpuHint}</p>
  </form>
}

const cpuHint = 'На CPU генерация обычно занимает 80–120 секунд и может длиться дольше.'

function RequestStatus({ state }: { state: RequestState<unknown> }) {
  return <>
    {state.busy && <div className="rag-progress">
      <span role="status"><LoaderCircle className="spin" />{state.phase ? phaseLabels[state.phase] : 'Запрос отправлен, ожидаем стадию'}</span>
      <span aria-live="off"><Clock3 />Ожидание {elapsed(state.elapsedMs)}</span>
    </div>}
    {state.error && <Notice error={state.error} />}
    {state.cancelled && <div className="rag-progress" role="status">
      Ожидание отменено после {elapsed(state.elapsedMs)}. Серверный слот может быть занят до завершения генерации.
    </div>}
  </>
}

function Metrics({ result }: { result: ChatResult }) {
  const { timings, usage } = result
  const fields: [string, number | null | undefined, (value: number) => string][] = [
    ['Общее время', timings.total_ms, seconds],
    ['В очереди', timings.queue_ms, seconds],
    ['Векторизация', timings.embedding_ms, seconds],
    ['Поиск', timings.search_ms, value => fmt(value, 2) + ' мс'],
    ['Генерация', timings.generation_ms, seconds],
    ['Входные токены', usage.input_tokens, value => fmt(value)],
    ['Из кэша', usage.cached_input_tokens, value => fmt(value)],
    ['Выходные токены', usage.output_tokens, value => fmt(value)],
    ['Скорость генерации', usage.tokens_per_second, value => fmt(value, 2) + ' токенов/с'],
  ]
  return <dl className="rag-metrics">
    {fields.map(([name, value, format]) => <div key={name}><dt>{name}</dt><dd>{value == null ? '—' : format(value)}</dd></div>)}
  </dl>
}

function SourceLocation({ source }: { source: Source }) {
  const location = [
    source.page == null ? null : 'Страница ' + source.page,
    source.section,
    source.position == null ? null : 'Позиция ' + fmt(source.position),
    source.score == null ? null : 'Score ' + fmt(source.score, 4),
  ].filter(Boolean).join(' · ')
  return location ? <small>{location}</small> : null
}

function ChunkPreview({ source }: { source: Source }) {
  const query = useLoad(source.chunk_id, signal => ragApi.fragment(source.document_id, source.chunk_id, signal))
  if (!query.data) return <Notice {...query} />
  return <pre className="rag-excerpt">{query.data.text}</pre>
}

function SourceItem({ source }: { source: Source }) {
  const [expanded, setExpanded] = useState(false)
  return <li className="rag-source">
    <strong>{source.title}</strong>
    <SourceLocation source={source} />
    {source.evidence.length > 0 && <blockquote className="rag-excerpt">{source.evidence.join('\n\n')}</blockquote>}
    <div className="actions">
      <button type="button" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
        <FileText />{expanded ? 'Свернуть фрагмент' : 'Показать фрагмент'}
      </button>
      <a className="jump" href={'/knowledge?document=' + encodeURIComponent(source.document_id)} target="_blank" rel="noopener">
        Открыть документ <ArrowUpRight />
      </a>
      <a className="jump" href={originalUrl(source.document_id)} download><Download />Скачать оригинал</a>
    </div>
    {expanded && <ChunkPreview source={source} />}
  </li>
}

function Sources({ sources }: { sources: Source[] }) {
  if (!sources.length) return null
  return <div className="rag-sources"><h3>Источники</h3>
    <ul>{sources.map(source => <SourceItem key={source.chunk_id} source={source} />)}</ul>
  </div>
}

function Answer({ result }: { result: ChatResult | RagResult }) {
  const sources = 'sources' in result ? result.sources : []
  const insufficient = 'status' in result && result.status === 'insufficient_context'
  return <>
    {insufficient && <div className="empty rag-no-context">Недостаточно информации в базе знаний</div>}
    <div className="rag-answer">{result.answer}</div>
    <Sources sources={sources} />
  </>
}

type Exchange<T> = { question: string; result: T }

export function Playground() {
  const [history, setHistory] = useState<Exchange<ChatResult>[]>([])
  const { state, run, cancel } = useGeneration<ChatResult>()

  async function submit(question: Question) {
    const turns: Turn[] = history.slice(-6).flatMap(({ question, result }): Turn[] => [
      { role: 'user', content: question }, { role: 'assistant', content: result.answer },
    ])
    const result = await run((id, signal) => ragApi.chat({ ...question, history: turns }, id, signal))
    if (result) setHistory(previous => [...previous, { question: question.question, result }])
    return result
  }

  return <>
    <Panel title="Чат с Qwen" action={<button type="button" onClick={() => setHistory([])} disabled={state.busy || !history.length}>Очистить чат</button>}>
      <p><strong>Прямой чат с локальной языковой моделью Qwen3 4B Instruct без использования RAG. Модель отвечает на основе знаний, полученных при обучении, и не обращается к документам базы знаний</strong></p>
      <p className="subtitle">История открытой страницы используется в диалоге.</p>
      <QuestionForm onSubmit={submit} busy={state.busy} onCancel={cancel} action="Отправить" cpuHint={cpuHint} />
      <RequestStatus state={state} />
    </Panel>
    {history.map(({ question, result }, index) => <Panel key={index} title="Ответ модели">
      <p className="rag-question">{question}</p><Answer result={result} />
      <details><summary>Метрики ответа</summary><Metrics result={result} /></details>
    </Panel>)}
  </>
}

export function RagAssistant() {
  const [history, setHistory] = useState<Exchange<RagResult>[]>([])
  const { state, run, cancel } = useGeneration<RagResult>()

  async function submit(question: Question) {
    const result = await run((id, signal) => ragApi.ask(question, id, signal))
    if (result) setHistory(previous => [...previous, { question: question.question, result }])
    return result
  }

  return <>
    <Panel title="Вопрос по базе знаний" action={<button type="button" onClick={() => setHistory([])} disabled={state.busy || !history.length}>Очистить чат</button>}>
      <p className="subtitle">Каждый вопрос ищет контекст заново. Укажите условия, важные для ответа, и проверьте цитаты.</p>
      <QuestionForm onSubmit={submit} busy={state.busy} onCancel={cancel} action="Спросить" cpuHint={cpuHint} />
      <RequestStatus state={state} />
    </Panel>
    {history.map(({ question, result }, index) => <Panel key={index} title="Ответ по документам">
      <p className="rag-question">{question}</p><Answer result={result} />
      <details><summary>Метрики ответа</summary><Metrics result={result} /></details>
    </Panel>)}
  </>
}

function BranchResult({ branch }: { branch: Comparison['llm'] | Comparison['rag'] }) {
  if (branch.status === 'failed') return <Notice error={problemMessage(branch.error)} />
  return <><Answer result={branch.result} /><details><summary>Метрики ветви</summary><Metrics result={branch.result} /></details></>
}

export function RagCompare() {
  const { state, run, cancel } = useGeneration<Comparison>()
  const result = state.result
  const ragStarted = state.sawRetrieval || state.phase === 'retrieving'
  const branches = [
    { title: 'LLM · без базы знаний', result: result?.llm, pending: 'Ожидание результата сравнения' },
    { title: 'RAG · с базой знаний', result: result?.rag, pending: ragStarted ? 'Обработка второй ветви' : 'Ожидание результата сравнения' },
  ]

  return <>
    <Panel title="Один вопрос для двух режимов">
      <QuestionForm onSubmit={question => run((id, signal) => ragApi.compare(question, id, signal))}
        busy={state.busy} onCancel={cancel} action="Сравнить ответы" cpuHint="Ветви выполняются последовательно. Сравнение может занять несколько минут." />
      <RequestStatus state={state} />
      {result?.total_ms != null && <p className="rag-hint">Общее время сравнения {seconds(result.total_ms)}</p>}
    </Panel>
    {(state.busy || result) && <div className="grid rag-compare">{branches.map(branch => <Panel key={branch.title} title={branch.title}>
      {branch.result ? <BranchResult branch={branch.result} /> : <div className="empty">{branch.pending}</div>}
    </Panel>)}</div>}
  </>
}

function FragmentCard({ fragment }: { fragment: Fragment }) {
  return <details className="rag-fragment">
    <summary>{fragment.title} · {fragment.score == null ? 'оценка —' : fmt(fragment.score, 4)}
      {' · '}{fragment.used_in_context ? 'В контексте' : 'Вне контекста'}</summary>
    <SourceLocation source={fragment} />
    <pre className="rag-excerpt">{fragment.text}</pre>
    <a className="jump" href={'/knowledge?document=' + encodeURIComponent(fragment.document_id)} target="_blank" rel="noopener">
      Открыть документ <ArrowUpRight />
    </a>
  </details>
}

function QualitySummary() {
  return <Panel title="Контроль качества рабочей версии">
    <p className="subtitle">Замер от 26.12.2026 на 30 вопросах. Это результаты этапа 3, а не метрики текущего запроса.</p>
    <Table head={['Показатель', 'Результат']} rows={[
      ['Hit@5', '20/20'],
      ['Фактическая точность RU', '6/10 (60%)'],
      ['Фактическая точность EN', '4/10 (40%)'],
      ['Корректное воздержание', '10/10'],
      ['Разрешимые ссылки', '17/17'],
    ]} />
    <p>Порог фактической точности 85% не достигнут. Qwen3 4B может неверно применять условия и сроки даже с доступной цитатой. Для важных решений сверяйте ответ с документом.</p>
  </Panel>
}

export function RagDiagnostics() {
  const query = useLoad('rag-settings', ragApi.settings)
  const { state, run, cancel } = useGeneration<Diagnostics>()
  const settings = query.data
  const result = state.result
  return <>
    <Panel title="Настройки RAG" action={<Search aria-hidden="true" />}>
      {settings ? <dl className="rag-metrics">
        {[
          ['Генерация', settings.generation_model], ['Эмбеддинги', settings.embedding_model],
          ['Размерность', settings.embedding_dimensions], ['Чанк, токены', settings.chunk_tokens],
          ['Перекрытие, токены', settings.overlap_tokens], ['Top-K', settings.top_k],
          ['Порог релевантности', settings.relevance_threshold == null ? '—' : fmt(settings.relevance_threshold, 4)],
        ].map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}
      </dl> : <Notice {...query} />}
    </Panel>
    <Panel title="Диагностика запроса">
      <QuestionForm onSubmit={question => run((id, signal) => ragApi.diagnose(question, id, signal))}
        busy={state.busy} onCancel={cancel} action="Выполнить запрос" cpuHint={cpuHint} />
      <RequestStatus state={state} />
    </Panel>
    {result && <>
      <Panel title="Метрики запроса"><Metrics result={result.result} />
        <p className="rag-hint">Прочерк означает, что сервис не вернул метрику для этой стадии.</p>
      </Panel>
      <Panel title="Ответ с источниками"><Answer result={result.result} /></Panel>
      <Panel title={'Найденные чанки · ' + result.fragments.length}>
        {result.fragments.length ? result.fragments.map(fragment => <FragmentCard fragment={fragment} key={fragment.chunk_id} />)
          : <Empty>Подходящих фрагментов нет</Empty>}
      </Panel>
    </>}
    <QualitySummary />
  </>
}

export function RagArchitecture() {
  const flows = [
    ['LLM Playground', ['Браузер', 'Вопрос и история диалога'], ['ASP.NET Core', 'Квоты, отмена и HTTP'], ['RagService', 'Формирует запрос к модели'], ['Ollama · Qwen3', 'Ответ из параметров модели и диалога']],
    ['Ответ с RAG', ['React → ASP.NET → RagService', 'Вопрос, квоты и очередь'], ['BGE-M3 → Qdrant', 'Эмбеддинг вопроса и поиск активных чанков'], ['Ollama · Qwen3', 'Ответ по вопросу и переданному контексту'], ['Браузер', 'Ответ, цитаты или недостаточно информации']],
    ['Индексация документов', ['Загрузка через ASP.NET', 'Административная сессия и проверка файла'], ['RagService', 'Извлечение текста и разбивка на чанки'], ['BGE-M3 → Qdrant', 'Эмбеддинги и хранение векторов'], ['SQLite и оригиналы', 'Публикация активной ревизии и чтение файла']],
  ] as const
  return <>
    <div className="line"><h2>Локальные LLM и RAG</h2><Workflow aria-hidden="true" /></div>
    {flows.map(([title, ...steps]) => <Panel key={title} title={title}>
      <div className="flow">{steps.map(([name, description], index) => <div key={name}>
        <b>{name}</b><span>{description}</span>{index < steps.length - 1 && <ArrowRight aria-hidden="true" />}
      </div>)}</div>
    </Panel>)}
    <Panel title="Сравнение и диагностика">
      <p>LLM vs RAG передаёт один вопрос двум последовательным вызовам Qwen. RAG добавляет результаты поиска по активным документам. Диагностика показывает, какие чанки попали в контекст, оценки поиска и фактические замеры стадий.</p>
    </Panel>
  </>
}
