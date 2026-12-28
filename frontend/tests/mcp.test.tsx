// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest'
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { McpAgent, McpExplorer } from '../src/Mcp'
import type { ChatResult, Step, Tool } from '../src/mcpApi'

const fetchMock = vi.fn<(url: string, init?: RequestInit) => Promise<Response>>()
const tool: Tool = {
  name: 'predict_car_price',
  description: 'Прогноз цены в USD',
  inputSchema: {
    type: 'object',
    required: ['year', 'manufacturer'],
    properties: {
      year: { type: 'integer', minimum: 1990, maximum: 2027 },
      manufacturer: { type: 'string' },
      fuel: { type: 'string', default: 'unknown' },
    },
  },
}
const result: Step = {
  name: tool.name, arguments: { year: 2018, manufacturer: 'toyota' },
  result: { currency: 'USD', prediction: 12345 }, is_error: false, duration_ms: 17,
}
const answer: ChatResult = {
  answer: 'Объём датасета составляет 254 375 строк.',
  steps: [
    { ...result, name: 'compare_models', arguments: {}, result: { primary_model: 'catboost' } },
    { ...result, name: 'get_dataset_statistics', arguments: {}, result: { total_rows: 254375 } },
  ],
  mode: 'native', duration_ms: 600,
}

beforeEach(() => vi.stubGlobal('fetch', fetchMock))
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  fetchMock.mockReset()
})

it('обнаруживает MCP-инструмент, формирует типизированные параметры и показывает фактический ответ', async () => {
  fetchMock.mockResolvedValueOnce(Response.json({ tools: [tool], protocol_version: '2025-11-25' }))
    .mockResolvedValueOnce(Response.json(result))
  render(<McpExplorer />)

  expect(await screen.findByText('Сервер доступен')).toBeVisible()
  expect(screen.getByText('2025-11-25')).toBeVisible()
  expect(screen.getByText(/Версия протокола MCP/)).toBeVisible()
  expect(screen.getByText(/Оценивает стоимость автомобиля в USD/)).toBeVisible()
  fireEvent.click(screen.getByText('JSON Schema входных параметров'))
  expect(screen.getByText(/"minimum": 1990/)).toBeVisible()
  fireEvent.change(screen.getByRole('spinbutton', { name: /Год выпуска/ }), { target: { value: '2018' } })
  fireEvent.change(screen.getByRole('textbox', { name: /Марка/ }), { target: { value: 'toyota' } })
  fireEvent.click(screen.getByRole('button', { name: 'Вызвать инструмент' }))

  expect(await screen.findByText(/"prediction": 12345/)).toBeVisible()
  const [url, init] = fetchMock.mock.calls[1]
  expect(url).toBe('/api/v1/mcp/call')
  expect(JSON.parse(String(init?.body))).toEqual({ name: tool.name, arguments: result.arguments })
  expect(screen.getByText('Ответ получен · 17 мс')).toBeVisible()
})

it('показывает недоступность шлюза и разрешает обновить список', async () => {
  fetchMock.mockResolvedValueOnce(Response.json({ detail: 'MCP gateway unavailable' }, { status: 502 }))
    .mockResolvedValueOnce(Response.json({ tools: [] }))
  render(<McpExplorer />)
  expect(await screen.findByRole('alert')).toHaveTextContent('MCP gateway unavailable')
  fireEvent.click(screen.getByRole('button', { name: 'Обновить список' }))
  expect(await screen.findByText('Сервер не объявил инструменты.')).toBeVisible()
})

it('показывает последовательность MCP-вызовов и передаёт историю при следующем сообщении', async () => {
  const line = JSON.stringify({ kind: 'result', result: answer }) + '\n'
  const bytes = new TextEncoder().encode(line)
  const split = line.indexOf(answer.answer) + 1
  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      controller.enqueue(bytes.slice(0, split))
      controller.enqueue(bytes.slice(split))
      controller.close()
    },
  })
  fetchMock.mockResolvedValueOnce(new Response(stream, {
    headers: { 'Content-Type': 'application/x-ndjson' },
  }))
    .mockResolvedValueOnce(Response.json({ ...answer, answer: 'Готово.', steps: [], mode: 'json_fallback' }))
  render(<McpAgent />)
  fireEvent.click(screen.getByRole('button', { name: 'Два инструмента' }))
  const prompt = screen.getByRole('textbox', { name: 'Сообщение агенту' }) as HTMLTextAreaElement
  const firstQuestion = prompt.value
  fireEvent.click(screen.getByRole('button', { name: 'Отправить' }))
  expect(await screen.findByText(answer.answer)).toBeVisible()
  const steps = within(screen.getByRole('list', { name: 'Вызовы MCP' })).getAllByRole('listitem')
  expect(steps[0]).toHaveTextContent('compare_models')
  expect(steps[1]).toHaveTextContent('get_dataset_statistics')
  expect(screen.getByText(/Нативный Tool Calling/)).toBeVisible()

  fireEvent.change(prompt, { target: { value: 'Спасибо!' } })
  fireEvent.click(screen.getByRole('button', { name: 'Отправить' }))
  expect(await screen.findByText('Готово.')).toBeVisible()
  expect(screen.getByText(/Резервный режим JSON/)).toBeVisible()
  expect(screen.getByText('Ответ без вызова MCP-инструментов')).toBeVisible()
  const [url, init] = fetchMock.mock.calls[1]
  expect(url).toBe('/api/v1/mcp/chat')
  expect(JSON.parse(String(init?.body))).toEqual({
    message: 'Спасибо!',
    history: [{ role: 'user', content: firstQuestion }, { role: 'assistant', content: answer.answer }],
  })
  fireEvent.click(screen.getByRole('button', { name: 'Очистить историю' }))
  expect(screen.queryByText(answer.answer)).not.toBeInTheDocument()
})

it('показывает пояснения к сценариям и форматирует ответ без исполнения HTML', async () => {
  const markdown = [
    '## Итог',
    '- **CatBoost**',
    '- `254375`',
    '',
    '```text',
    '<svg onload=alert(1)>',
    '```',
    '',
    '| Метрика | Значение |',
    '| --- | ---: |',
    '| MAE | 3430,77 |',
    '',
    '[Документация](https://example.com/docs)',
    '[Выполнить](javascript:alert(1))',
    '<img src=x onerror=alert(1)>',
  ].join('\n')
  fetchMock.mockResolvedValueOnce(Response.json({ ...answer, answer: markdown, steps: [] }))
  const { container } = render(<McpAgent />)
  expect(screen.getByText(/около 6 минут или дольше/)).toBeVisible()
  const example = screen.getByRole('button', { name: 'Простой вопрос' })
  expect(example).toHaveAccessibleDescription('Модель отвечает без обращения к MCP.')
  fireEvent.click(example)
  expect(screen.getByRole('textbox', { name: 'Сообщение агенту' })).toHaveValue('Какого цвета апельсин?')
  fireEvent.click(screen.getByRole('button', { name: 'Отправить' }))
  expect(await screen.findByRole('heading', { name: 'Итог' })).toBeVisible()
  expect(screen.getByText('CatBoost').tagName).toBe('STRONG')
  expect(screen.getByText('254375').tagName).toBe('CODE')
  expect(screen.getByRole('cell', { name: '3430,77' })).toBeVisible()
  expect(screen.getByRole('link', { name: 'Документация' })).toHaveAttribute('href', 'https://example.com/docs')
  expect(screen.queryByRole('link', { name: 'Выполнить' })).not.toBeInTheDocument()
  expect(container.querySelector('.mcp-markdown img, .mcp-markdown svg')).toBeNull()
  expect(screen.getByText(/<img src=x onerror=alert/)).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: 'Очистить историю' }))
})

it('показывает события до ответа и игнорирует запоздавший результат после отмены', async () => {
  let stream!: ReadableStreamDefaultController<Uint8Array>
  const body = new ReadableStream<Uint8Array>({ start(controller) { stream = controller } })
  fetchMock.mockResolvedValueOnce(new Response(body, {
    headers: { 'Content-Type': 'application/x-ndjson' },
  }))
  render(<McpAgent />)
  fireEvent.change(screen.getByRole('textbox', { name: 'Сообщение агенту' }), {
    target: { value: 'Сравни модели' },
  })
  fireEvent.click(screen.getByRole('button', { name: 'Отправить' }))
  const encode = (value: string) => new TextEncoder().encode(value)
  stream.enqueue(encode('{"kind":"progress","phase":"model",'))
  stream.enqueue(encode('"model_turn":1}\n'))
  expect(await screen.findByText('Ожидание модели · раунд 1')).toBeVisible()
  expect(screen.queryByText(answer.answer)).not.toBeInTheDocument()
  const signal = fetchMock.mock.calls[0][1]?.signal
  fireEvent.click(screen.getByRole('button', { name: 'Отменить ожидание' }))
  expect(signal?.aborted).toBe(true)
  await act(async () => {
    stream.enqueue(encode(JSON.stringify({ kind: 'result', result: answer }) + '\n'))
    stream.close()
  })
  expect(screen.queryByText(answer.answer)).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Отправить' })).toBeEnabled()
})
