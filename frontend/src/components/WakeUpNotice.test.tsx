import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { WakeUpNotice } from './WakeUpNotice.tsx'

function renderNotice() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <WakeUpNotice slowAfterMs={20} />
    </QueryClientProvider>,
  )
}

describe('WakeUpNotice', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('explains the wait while a sleeping backend starts up', async () => {
    let wake = () => {}
    vi.stubGlobal(
      'fetch',
      vi.fn(
        () =>
          new Promise<Response>(
            (resolve) => (wake = () => resolve(Response.json({ status: 'ok', version: '1' }))),
          ),
      ),
    )
    renderNotice()

    expect(await screen.findByRole('status')).toHaveTextContent(/Waking up the server/)
    wake()
    await vi.waitFor(() => expect(screen.queryByRole('status')).not.toBeInTheDocument())
  })

  it('stays hidden when the backend answers quickly', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => Response.json({ status: 'ok', version: '1' })),
    )
    renderNotice()
    await new Promise((resolve) => setTimeout(resolve, 60))
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
  })
})
