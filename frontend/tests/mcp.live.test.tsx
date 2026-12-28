// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest'
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { McpAgent, McpExplorer } from '../src/Mcp'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

it.runIf(process.env.MCP_UI_LIVE === '1')('отображает фактический ответ ML API через Vite, ASP.NET и MCP', async () => {
  const request = globalThis.fetch
  vi.stubGlobal('fetch', (path: string, init?: RequestInit) =>
    request(new URL(path, 'http://localhost:5173'), init))
  render(<McpExplorer />)

  const tools = await screen.findByRole('heading', { name: 'Инструменты' }, { timeout: 15_000 })
  const panel = tools.closest('section')
  expect(panel).not.toBeNull()
  expect(within(panel!).getAllByRole('button')).toHaveLength(5)
  fireEvent.click(screen.getByRole('button', { name: 'get_model_metrics' }))
  fireEvent.click(screen.getByText('JSON Schema входных параметров'))
  expect(screen.getByText(/"properties":/)).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: 'Вызвать инструмент' }))

  const output = await screen.findByText(/"primary_model": "catboost"/, {}, { timeout: 15_000 })
  expect(output).toHaveTextContent('"train": 177977')
  expect(output).toBeVisible()
  expect(screen.getByText(/Ответ получен/)).toBeVisible()

  cleanup()
  render(<McpAgent />)
  fireEvent.click(screen.getByRole('button', { name: 'Два инструмента' }))
  const prompt = screen.getByRole<HTMLTextAreaElement>('textbox', { name: 'Сообщение агенту' })
  expect(prompt.value).toContain('test MAE')
}, 40_000)
