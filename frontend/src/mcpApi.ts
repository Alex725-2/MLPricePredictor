const base = '/api/v1/mcp'

export type Schema = {
  type?: string
  title?: string
  description?: string
  minimum?: number
  maximum?: number
  minLength?: number
  maxLength?: number
  default?: unknown
  enum?: unknown[]
  anyOf?: Schema[]
  properties?: Record<string, Schema>
  required?: string[]
}

export type Tool = { name: string; description?: string; inputSchema: Schema }
export type ToolRequest = { name: string; arguments: Record<string, unknown> }
export type Step = ToolRequest & { result: unknown; is_error: boolean; duration_ms: number }
export type Turn = { role: 'user' | 'assistant'; content: string }
export type ChatResult = { answer: string; steps: Step[]; mode: string; duration_ms: number; error?: string | null }
export type ChatProgress = {
  phase: 'model' | 'tool' | 'tool_result' | 'answer'
  name?: string
  model_turn: number
  is_error?: boolean
}
const chatStream = 'application/x-ndjson'

async function request<T>(path: string, signal: AbortSignal, payload?: object, progress?: (event: ChatProgress) => void): Promise<T> {
  const response = await fetch(base + path, {
    signal,
    credentials: 'same-origin',
    cache: 'no-store',
    ...(payload === undefined ? {} : {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', ...(progress ? { Accept: chatStream } : {}) },
      body: JSON.stringify(payload),
    }),
  })
  if (response.ok && progress && response.headers?.get('content-type')?.split(';')[0] === chatStream && response.body) {
    const reader = response.body.pipeThrough(new TextDecoderStream()).getReader()
    let tail = ''
    try {
      for (;;) {
        const { value, done } = await reader.read()
        if (done) break
        const lines = (tail + value).split('\n')
        tail = lines.pop() ?? ''
        for (const line of lines) {
          if (!line) continue
          const event = JSON.parse(line)
          if (event.kind === 'progress') progress(event)
          if (event.kind === 'result') return event.result as T
          if (event.kind === 'error') throw new Error(event.detail)
        }
      }
    } finally {
      await reader.cancel().catch(() => undefined)
      reader.releaseLock()
    }
    throw new Error('Поток событий завершился без ответа агента.')
  }
  const body = await response.json().catch(() => undefined)
  if (!response.ok) {
    const detail = typeof body?.detail === 'string' ? body.detail : body?.title
    throw new Error(typeof detail === 'string' ? detail : 'Ошибка шлюза MCP (HTTP ' + response.status + ').')
  }
  if (body === undefined || body === null || typeof body !== 'object') {
    throw new Error('Шлюз MCP вернул некорректный ответ.')
  }
  return body as T
}

export const mcpApi = {
  tools: (signal: AbortSignal) => request<{ tools: Tool[]; protocol_version?: string }>('/tools', signal),
  call: (payload: ToolRequest, signal: AbortSignal) => request<Step>('/call', signal, payload),
  chat: (message: string, history: Turn[], signal: AbortSignal, progress?: (event: ChatProgress) => void) =>
    request<ChatResult>('/chat', signal, { message, history }, progress),
}
