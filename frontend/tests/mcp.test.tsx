// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest'
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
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
  fetchMock.mockResolvedValueOnce(Response.json(answer))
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
  const [url, init] = fetchMock.mock.calls[1]
  expect(url).toBe('/api/v1/mcp/chat')
  expect(JSON.parse(String(init?.body))).toEqual({
    message: 'Спасибо!',
    history: [{ role: 'user', content: firstQuestion }, { role: 'assistant', content: answer.answer }],
  })
  fireEvent.click(screen.getByRole('button', { name: 'Очистить историю' }))
  expect(screen.queryByText(answer.answer)).not.toBeInTheDocument()
})
