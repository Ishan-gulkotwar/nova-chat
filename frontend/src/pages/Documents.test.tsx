import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, useLocation } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import App from '../App.tsx'
import { FakeBackend } from '../test/fakeBackend.ts'

let backend: FakeBackend

function LocationProbe() {
  return <div data-testid="location">{useLocation().pathname}</div>
}

function renderApp(path: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <App />
        <LocationProbe />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

const pdf = (name = 'report.pdf') => new File(['%PDF-1.4 fake'], name, { type: 'application/pdf' })

describe('Chatting with documents', () => {
  beforeEach(() => {
    backend = new FakeBackend()
    backend.install()
    backend.signInAs('admin@example.com')
  })

  afterEach(() => {
    vi.unstubAllGlobals()
    localStorage.clear()
  })

  it('uploads a document, shows it being indexed, and cites it in the answer', async () => {
    const id = backend.add('Launch planning')
    const user = userEvent.setup()
    renderApp(`/c/${id}`)
    await screen.findByRole('option', { name: 'llama3.2' })

    await user.upload(screen.getByLabelText('Attach documents'), pdf())

    const chip = await screen.findByRole('listitem', { name: 'report.pdf' })
    expect(within(chip).getByRole('status')).toHaveTextContent('Indexing…')
    await vi.waitFor(() => expect(within(chip).getByRole('status')).toHaveTextContent('✓'), { timeout: 3000 })

    backend.streamPlan = { chunks: ['It launches on March 14 ', '[1].'] }
    await user.type(screen.getByLabelText('Message'), 'When is the launch?{Enter}')

    await screen.findByText(/It launches on March 14/)
    const sources = await screen.findByLabelText('Sources')
    expect(within(sources).getByText('report.pdf')).toBeInTheDocument()
    expect(within(sources).getByText('· p. 2')).toBeInTheDocument()
    // Expanding a source reveals the excerpt the model was given.
    await user.click(within(sources).getByText('report.pdf'))
    expect(within(sources).getByText('The launch date is March 14.')).toBeVisible()
  })

  it('hides sources the answer does not cite', async () => {
    const id = backend.add('Launch planning')
    const user = userEvent.setup()
    renderApp(`/c/${id}`)
    await screen.findByRole('option', { name: 'llama3.2' })
    await user.upload(screen.getByLabelText('Attach documents'), pdf())
    const chip = await screen.findByRole('listitem', { name: 'report.pdf' })
    await vi.waitFor(() => expect(within(chip).getByRole('status')).toHaveTextContent('✓'), { timeout: 3000 })

    backend.streamPlan = { chunks: ['15% of 240 is 36.'] }
    await user.type(screen.getByLabelText('Message'), "What's 15% of 240?{Enter}")

    await screen.findByText('15% of 240 is 36.')
    await vi.waitFor(() => expect(screen.queryByLabelText('Sources')).not.toBeInTheDocument())
  })

  it('attaching a file in a new chat creates the chat first', async () => {
    const user = userEvent.setup()
    renderApp('/')
    await screen.findByRole('option', { name: 'llama3.2' })

    await user.upload(screen.getByLabelText('Attach documents'), pdf('notes.md'))

    expect(await screen.findByRole('listitem', { name: 'notes.md' })).toBeInTheDocument()
    const [chatId] = backend.conversations.keys()
    expect(screen.getByTestId('location')).toHaveTextContent(`/c/${chatId}`)
  })

  it('shows the server error for an unsupported file', async () => {
    const id = backend.add('Files')
    const user = userEvent.setup({ applyAccept: false }) // let the "wrong" file through to the server
    renderApp(`/c/${id}`)
    await screen.findByRole('option', { name: 'llama3.2' })

    await user.upload(screen.getByLabelText('Attach documents'), new File(['x'], 'photo.png'))

    expect(await screen.findByRole('alert')).toHaveTextContent('Unsupported file type')
  })

  it('removes a document from the chat', async () => {
    const id = backend.add('Cleanup')
    const user = userEvent.setup()
    renderApp(`/c/${id}`)
    await screen.findByRole('option', { name: 'llama3.2' })
    await user.upload(screen.getByLabelText('Attach documents'), pdf())

    await user.click(await screen.findByRole('button', { name: 'Remove report.pdf' }))

    await vi.waitFor(() =>
      expect(screen.queryByRole('listitem', { name: 'report.pdf' })).not.toBeInTheDocument(),
    )
    expect(backend.documents.get(id)).toEqual([])
  })

  it('shows a warning when documents could not be searched', async () => {
    const id = backend.add('Outage')
    backend.streamWarning = "Couldn't search your documents: embedding model is down"
    const user = userEvent.setup()
    renderApp(`/c/${id}`)
    await screen.findByRole('option', { name: 'llama3.2' })

    await user.type(screen.getByLabelText('Message'), 'hi{Enter}')

    expect(await screen.findByText(/Couldn't search your documents/)).toBeInTheDocument()
    expect(await screen.findByText('world')).toBeInTheDocument() // the answer still arrives
  })
})
