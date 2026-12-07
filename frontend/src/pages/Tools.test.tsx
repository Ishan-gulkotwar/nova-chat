import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import App from '../App.tsx'
import { FakeBackend } from '../test/fakeBackend.ts'

let backend: FakeBackend

function renderApp(path: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

const streamBodies = () =>
  backend.requests
    .filter((r) => r.path.endsWith('/messages/stream'))
    .map((r) => r.body as Record<string, unknown>)

describe('Tools', () => {
  beforeEach(() => {
    backend = new FakeBackend()
    backend.install()
    backend.signInAs('admin@example.com')
  })

  afterEach(() => {
    vi.unstubAllGlobals()
    localStorage.clear()
  })

  it('shows the tools the model used and cites web results with links', async () => {
    const id = backend.add('Research')
    const user = userEvent.setup()
    renderApp(`/c/${id}`)
    await screen.findByRole('option', { name: 'llama3.2' })

    // Tools are on by default.
    expect(screen.getByRole('button', { name: '🔧 Tools' })).toHaveAttribute('aria-pressed', 'true')
    backend.streamPlan = { chunks: ['Nova launches March 14 [1].'] }
    await user.type(screen.getByLabelText('Message'), 'When does Nova launch?{Enter}')

    const activity = await screen.findByRole('list', { name: 'Tool activity' })
    expect(within(activity).getByText('Searched "nova launch date" · 1 results')).toBeInTheDocument()
    expect(streamBodies()[0].use_tools).toBe(true)

    const sources = screen.getByLabelText('Sources')
    expect(within(sources).getByText('Nova launch announcement')).toBeInTheDocument()
    await user.click(within(sources).getByText('Nova launch announcement'))
    expect(within(sources).getByRole('link', { name: /Open news\.example\.com/ })).toHaveAttribute(
      'href',
      'https://news.example.com/nova',
    )
  })

  it('turning Tools off is remembered and sent with the next message', async () => {
    const id = backend.add('No tools')
    const user = userEvent.setup()
    renderApp(`/c/${id}`)
    await screen.findByRole('option', { name: 'llama3.2' })

    await user.click(screen.getByRole('button', { name: '🔧 Tools' }))
    expect(screen.getByRole('button', { name: '🔧 Tools' })).toHaveAttribute('aria-pressed', 'false')
    expect(localStorage.getItem('nova-chat.tools-enabled')).toBe('false')

    await user.type(screen.getByLabelText('Message'), 'hi{Enter}')
    await screen.findByText('world')
    expect(streamBodies()[0].use_tools).toBe(false)
    expect(screen.queryByRole('list', { name: 'Tool activity' })).not.toBeInTheDocument()
  })

  it('marks failed tool calls and shows their exact arguments', async () => {
    backend.toolPlan = [
      {
        name: 'read_web_page',
        arguments: { url: 'http://localhost/admin' },
        ok: false,
        summary: "That address is on a private or internal network, so it can't be read.",
      },
    ]
    const id = backend.add('Blocked')
    const user = userEvent.setup()
    renderApp(`/c/${id}`)
    await screen.findByRole('option', { name: 'llama3.2' })

    await user.type(screen.getByLabelText('Message'), 'read http://localhost/admin{Enter}')

    const item = await screen.findByText(/private or internal network/)
    expect(item.closest('li')).toHaveAttribute('data-status', 'failed')
    await user.click(item)
    expect(screen.getByText(/"url": "http:\/\/localhost\/admin"/)).toBeVisible()
  })

  it('shows saved tool activity when a chat is reopened', async () => {
    const id = backend.add('Earlier')
    const conversation = backend.conversations.get(id)!
    conversation.messages.push({
      id: 999,
      role: 'assistant',
      content: '42',
      model: 'llama3.2:latest',
      provider: 'ollama',
      status: 'done',
      error: null,
      tool_calls: [
        { id: 'x', name: 'calculator', arguments: { expression: '6*7' }, ok: true, summary: '6*7 = 42' },
      ],
      created_at: '2026-01-01T00:00:00Z',
    })
    renderApp(`/c/${id}`)

    expect(await screen.findByText('6*7 = 42')).toBeInTheDocument()
  })
})
