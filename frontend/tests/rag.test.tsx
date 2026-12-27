// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { KnowledgeBase } from '../src/Knowledge'
import { Playground, RagAssistant, RagCompare, RagDiagnostics } from '../src/Rag'
import { ragBase, type ChatResult, type RagDocument, type Source } from '../src/ragApi'

const documentId = 'c0a80101-0001-4f52-b200-c0a801010001'
const revisionId = 'c0a80101-0001-4f52-b200-c0a801010002'
const chunkId = 'c0a80101-0001-4f52-b200-c0a801010003'
const jobId = 'c0a80101-0001-4f52-b200-c0a801010004'
const path = '/documents/' + documentId
const document: RagDocument = {
  document_id: documentId, title: 'Гарантия', status: 'ready', active_chunk_count: 2,
  media_type: 'text/plain', size_bytes: 4096,
}
const answer: ChatResult = {
  answer: 'Текст ответа',
  timings: { total_ms: 81234, queue_ms: 0, embedding_ms: 230, search_ms: 13.72, generation_ms: 80000 },
  usage: { input_tokens: 110, cached_input_tokens: null, output_tokens: 41, tokens_per_second: 1.7 },
}
const source: Source = {
  document_id: documentId, revision_id: revisionId, chunk_id: chunkId, title: document.title,
  evidence: ['Цитата о гарантии'], score: .7512, page: 2, section: 'Условия', position: 11,
  url: ragBase + path + '/chunks/' + chunkId,
}
const fetchMock = vi.fn<(url: string, init?: RequestInit) => Promise<Response>>()
const ok = (payload: unknown, status = 200) => Promise.resolve(Response.json(payload, { status }))
const submit = (action: string) => {
  fireEvent.change(screen.getByLabelText('Вопрос'), { target: { value: 'Сколько действует гарантия?' } })
  fireEvent.click(screen.getByRole('button', { name: action }))
}

beforeEach(() => vi.stubGlobal('fetch', fetchMock))
afterEach(() => {
  cleanup()
  vi.useRealTimers()
  vi.unstubAllGlobals()
  fetchMock.mockReset()
})

describe('Генерация RAG', () => {
  it('показывает фактическую стадию и прошедшее время, отменяет запрос', async () => {
    vi.useFakeTimers()
    fetchMock.mockImplementation((url, init) => {
      if (url.includes('/progress/')) return ok({ phase: 'generating' })
      return new Promise((_resolve, reject) => {
        init?.signal?.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')), { once: true })
      })
    })
    render(<Playground />)
    submit('Отправить')
    const request = fetchMock.mock.calls[0]
    expect(request[0]).toMatch(/\/chat\?progress_id=[0-9a-f-]{36}$/)
    await act(() => vi.advanceTimersByTimeAsync(1500))
    expect(screen.getByText('Модель формирует ответ')).toBeVisible()
    expect(screen.getByText('Ожидание 0:01')).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: 'Отменить запрос' }))
    expect(request[1]?.signal?.aborted).toBe(true)
    expect(screen.getByRole('status')).toHaveTextContent('Ожидание отменено')
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('сохраняет результат второй ветви сравнения при частичном отказе', async () => {
    fetchMock.mockImplementation(() => ok({
      llm: { status: 'failed', error: { status: 503 }, result: null },
      rag: { status: 'insufficient_context', result: { ...answer, status: 'insufficient_context', answer: 'Подтверждения нет', sources: [] }, error: null },
      total_ms: 81000,
    }))
    render(<RagCompare />)
    submit('Сравнить ответы')
    expect(await screen.findByText('Подтверждения нет')).toBeVisible()
    expect(screen.getByRole('alert')).toHaveTextContent('RagService временно недоступен')
    expect(screen.getByText('Недостаточно информации в базе знаний')).toBeVisible()
    expect(screen.getByText(/Общее время сравнения/)).toBeVisible()
  })

  it('открывает доказательство и оригинал, сохраняя диалог при просмотре фрагмента', async () => {
    fetchMock.mockImplementation(url => url.includes('/chunks/')
      ? ok({ ...source, text: 'Полный текст фрагмента' })
      : ok({ ...answer, status: 'answered', sources: [source] }))
    render(<RagAssistant />)
    submit('Спросить')
    expect(await screen.findByText('Цитата о гарантии')).toBeVisible()
    expect(screen.getByRole('link', { name: 'Открыть документ' })).toHaveAttribute('href', '/knowledge?document=' + documentId)
    expect(screen.getByRole('link', { name: 'Скачать оригинал' })).toHaveAttribute('href', ragBase + path + '/original')
    fireEvent.click(screen.getByRole('button', { name: 'Показать фрагмент' }))
    expect(await screen.findByText('Полный текст фрагмента')).toBeVisible()
    expect(screen.getByText('Текст ответа')).toBeVisible()
  })

  it('показывает серверные метрики и отличает null от нулевого значения', async () => {
    fetchMock.mockImplementation(url => url.endsWith('/settings')
      ? ok({ generation_model: 'qwen3:4b-instruct', embedding_model: 'bge-m3', embedding_dimensions: 1024,
        chunk_tokens: 400, overlap_tokens: 60, top_k: 5, relevance_threshold: .5273 })
      : ok({ result: { ...answer, status: 'answered', sources: [] }, fragments: [] }))
    render(<RagDiagnostics />)
    expect(await screen.findByText('qwen3:4b-instruct')).toBeVisible()
    submit('Выполнить запрос')
    expect(await screen.findByText('13,72 мс')).toBeVisible()
    expect(screen.getByText('0,00 с')).toBeVisible()
    expect(screen.getByText('—')).toBeVisible()
    expect(screen.getByText('6/10 (60%)')).toBeVisible()
  })
})

describe('База знаний', () => {
  it('открывает опубликованный документ по прямой ссылке без сессии', async () => {
    fetchMock.mockImplementation(url => url.endsWith('/text') ? ok({ text: 'Опубликованный текст', truncated: true })
      : url.endsWith(path) ? ok(document) : ok({ items: [document], offset: 0, limit: 100, total: 1 }))
    render(<MemoryRouter initialEntries={['/knowledge?document=' + documentId]}><KnowledgeBase /></MemoryRouter>)
    expect(await screen.findByText('Опубликованный текст')).toBeVisible()
    expect(screen.getByText(/Показана часть текста/)).toBeVisible()
    expect(screen.getByRole('link', { name: 'Скачать оригинал' })).toHaveAttribute('href', ragBase + path + '/original')
    expect(screen.queryByRole('button', { name: 'Переиндексировать Гарантия' })).not.toBeInTheDocument()
    expect(fetchMock.mock.calls.every(([, options]) => options?.credentials === 'omit')).toBe(true)
  })

  it.each([false, true])('передаёт CSRF и проверяет принятое задание (сессия истекла: %s)', async (expired) => {
    fetchMock.mockImplementation((url, options) => {
      if (url.endsWith('/admin/session')) {
        return options?.method === 'POST'
          ? Promise.resolve(new Response(null, { status: 204, headers: { 'X-CSRF-Token': 'session-csrf' } }))
          : ok({ status: 401 }, 401)
      }
      if (url.endsWith('/reindex')) return ok({ job_id: jobId, status_url: '/api/v1/jobs/' + jobId }, 202)
      if (url.endsWith('/jobs/' + jobId)) return expired
        ? ok({ status: 404 }, 404) : ok({ job_id: jobId, status: 'succeeded' })
      return ok({ items: [document], offset: 0, limit: 100, total: 1 })
    })
    render(<MemoryRouter><KnowledgeBase /></MemoryRouter>)
    fireEvent.click(screen.getByRole('button', { name: 'Управление документами' }))
    const login = screen.getByRole('button', { name: 'Войти' })
    await waitFor(() => expect(login).toBeEnabled())
    fireEvent.change(screen.getByLabelText('Административный пароль'), { target: { value: 'temporary-password' } })
    fireEvent.click(login)
    fireEvent.click(await screen.findByRole('button', { name: 'Переиндексировать Гарантия' }))
    const mutation = fetchMock.mock.calls.find(([url]) => url.endsWith('/reindex'))
    expect(mutation?.[1]?.headers).toEqual({ 'X-CSRF-Token': 'session-csrf' })
    expect(mutation?.[1]?.credentials).toBe('same-origin')
    if (expired) {
      expect(await screen.findByText(/Сессия истекла/, {}, { timeout: 3500 })).toBeVisible()
      expect(screen.getByLabelText('Административный пароль')).toBeVisible()
    } else {
      expect(await screen.findByText('Переиндексация · Завершено', {}, { timeout: 3500 })).toBeVisible()
      expect(screen.queryByLabelText('Административный пароль')).not.toBeInTheDocument()
    }
  })
})
