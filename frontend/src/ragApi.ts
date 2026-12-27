export const ragBase = '/api/v1/rag'
export const maxDocumentBytes = 5 * 1024 * 1024
export type Language = 'ru' | 'en'
export type Question = { question: string; language?: Language }
export type Turn = { role: 'user' | 'assistant'; content: string }
export type Timings = {
  queue_ms: number | null
  embedding_ms: number | null
  search_ms: number | null
  generation_ms: number | null
  total_ms: number
}
export type Usage = {
  input_tokens: number | null
  cached_input_tokens: number | null
  output_tokens: number | null
  tokens_per_second: number | null
}
export type Source = {
  document_id: string
  revision_id: string
  chunk_id: string
  title: string
  score: number | null
  page: number | null
  section: string | null
  position: number | null
  url: string | null
  evidence: string[]
}
export type ChatResult = { answer: string; timings: Timings; usage: Usage }
export type RagResult = ChatResult & {
  status: 'answered' | 'insufficient_context'
  sources: Source[]
}
type Problem = { status: number; correlation_id?: string }
type Branch<T> =
  | { status: 'failed'; error: Problem; result: null }
  | { status: 'answered' | 'insufficient_context'; result: T; error: null }
export type Comparison = {
  llm: Branch<ChatResult>
  rag: Branch<RagResult>
  total_ms: number | null
}
export type Fragment = Source & { text: string; used_in_context: boolean }
export type Diagnostics = { result: RagResult; fragments: Fragment[] }
export type Settings = {
  generation_model: string
  embedding_model: string
  embedding_dimensions: number
  chunk_tokens: number
  overlap_tokens: number
  top_k: number
  relevance_threshold: number | null
}
export type Phase = 'queued' | 'retrieving' | 'generating' | 'completed' | 'failed'
export type RagDocument = {
  document_id: string
  title: string
  status: 'queued' | 'indexing' | 'ready' | 'failed'
  active_chunk_count: number
  media_type: string
  size_bytes: number
}
export type Preview = { text: string; truncated: boolean }
export type AcceptedJob = { job_id: string; status_url: string }
export type Job = {
  job_id: string
  status: 'queued' | 'running' | 'succeeded' | 'failed'
  document_id?: string | null
  error_code?: string | null
}

const uuid = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i
export const isRagId = (id: string) => uuid.test(id)
const documentPath = (id: string) => '/documents/' + encodeURIComponent(id)
export const originalUrl = (id: string) => ragBase + documentPath(id) + '/original'

const messages: Record<number, string> = {
  401: 'Проверьте пароль или войдите снова.',
  403: 'Операция недоступна. Для управления документами требуется действующая сессия.',
  404: 'Документ, фрагмент или задание недоступно.',
  408: 'Истекло время загрузки файла.',
  409: 'Операция уже запланирована. Дождитесь окончания задания.',
  413: 'Размер запроса превышает допустимый предел.',
  415: 'Формат файла не поддерживается. Используйте TXT, Markdown или PDF с текстовым слоем.',
  422: 'Запрос не прошёл проверку. Сократите вопрос или проверьте содержимое файла.',
  429: 'Достигнут лимит запросов или очередь заполнена.',
  502: 'RagService вернул ошибку обработки запроса.',
  503: 'RagService временно недоступен.',
  504: 'На сервере истекло время ожидания. Запрос можно отправить снова.',
}

export function problemMessage({ status, correlation_id }: Problem) {
  const message = messages[status] ?? 'Не удалось обработать запрос.'
  return correlation_id && uuid.test(correlation_id) ? message + ' Номер обращения ' + correlation_id + '.' : message
}

export class RagError extends Error {
  constructor(readonly status: number, correlationId?: string, retryAfter?: string | null) {
    super(problemMessage({ status, correlation_id: correlationId }) +
      (status === 429 && retryAfter && /^\d{1,5}$/.test(retryAfter) ? ' Повторите через ' + retryAfter + ' с.' : ''))
  }
}

async function call(path: string, signal: AbortSignal, init?: RequestInit): Promise<Response> {
  let response: Response
  try {
    response = await fetch(ragBase + path, { credentials: 'same-origin', ...init, signal, cache: 'no-store' })
  } catch (error) {
    if (signal.aborted) throw error
    throw new Error('Нет соединения с API. Проверьте запуск приложения и RagService.')
  }
  if (!response.ok) {
    const problem: Problem | null = await response.json().catch(() => null)
    throw new RagError(response.status, problem?.correlation_id ?? response.headers.get('X-Correlation-ID') ?? undefined,
      response.headers.get('Retry-After'))
  }
  return response
}

async function json<T>(path: string, signal: AbortSignal, init?: RequestInit): Promise<T> {
  const response = await call(path, signal, init)
  try {
    return await response.json() as T
  } catch (error) {
    if (signal.aborted) throw error
    throw new RagError(502, response.headers.get('X-Correlation-ID') ?? undefined)
  }
}

function generate<T>(path: string, body: Question, progressId: string, signal: AbortSignal) {
  return json<T>(path + '?progress_id=' + encodeURIComponent(progressId), signal, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  })
}

function mutation(method: 'POST' | 'DELETE', token: string, body?: FormData): RequestInit {
  return { method, headers: { 'X-CSRF-Token': token }, body }
}

export const ragApi = {
  chat: (body: Question & { history: Turn[] }, id: string, signal: AbortSignal) =>
    generate<ChatResult>('/chat', body, id, signal),
  ask: (body: Question, id: string, signal: AbortSignal) =>
    generate<RagResult>('/ask', body, id, signal),
  compare: (body: Question, id: string, signal: AbortSignal) =>
    generate<Comparison>('/compare', body, id, signal),
  diagnose: (body: Question, id: string, signal: AbortSignal) =>
    generate<Diagnostics>('/diagnostics/query', body, id, signal),
  phase: (id: string, signal: AbortSignal) => json<{ phase: Phase }>('/progress/' + encodeURIComponent(id), signal),
  settings: (signal: AbortSignal) => json<Settings>('/diagnostics/settings', signal),
  documents: (offset: number, managed: boolean, signal: AbortSignal) =>
    json<{ items: RagDocument[]; offset: number; limit: number; total: number }>(
      '/documents?limit=100&offset=' + offset, signal, managed ? undefined : { credentials: 'omit' }),
  document: (id: string, managed: boolean, signal: AbortSignal) =>
    json<RagDocument>(documentPath(id), signal, managed ? undefined : { credentials: 'omit' }),
  preview: (id: string, signal: AbortSignal) =>
    json<Preview>(documentPath(id) + '/text', signal, { credentials: 'omit' }),
  fragment: (documentId: string, chunkId: string, signal: AbortSignal) =>
    json<Fragment>(documentPath(documentId) + '/chunks/' + encodeURIComponent(chunkId), signal),
  job: (id: string, signal: AbortSignal) => json<Job>('/jobs/' + encodeURIComponent(id), signal),
  session: (signal: AbortSignal) => json<{ csrf_token: string }>('/admin/session', signal),
  async login(password: string, signal: AbortSignal) {
    const response = await call('/admin/session', signal, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ password }),
    })
    const token = response.headers.get('X-CSRF-Token')
    return token || (await ragApi.session(signal)).csrf_token
  },
  logout: (token: string, signal: AbortSignal) => call('/admin/session', signal, mutation('DELETE', token)),
  upload(file: File, token: string, signal: AbortSignal) {
    const data = new FormData()
    data.append('file', file)
    return json<AcceptedJob>('/documents', signal, mutation('POST', token, data))
  },
  reindex: (id: string, token: string, signal: AbortSignal) =>
    json<AcceptedJob>(documentPath(id) + '/reindex', signal, mutation('POST', token)),
  remove: (id: string, token: string, signal: AbortSignal) =>
    json<AcceptedJob>(documentPath(id), signal, mutation('DELETE', token)),
}
