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

function renderApp(path = '/') {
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

async function fillLogin(email: string, password: string) {
  const user = userEvent.setup()
  const form = await screen.findByRole('form', { name: 'Log in' })
  await user.type(within(form).getByLabelText('Email'), email)
  await user.type(within(form).getByLabelText('Password'), password)
  await user.click(within(form).getByRole('button', { name: 'Log in' }))
  return user
}

describe('Authentication', () => {
  beforeEach(() => {
    backend = new FakeBackend()
    backend.install()
  })

  afterEach(() => {
    vi.unstubAllGlobals()
    localStorage.clear()
  })

  it('sends logged-out visitors to the login page, then back where they were going', async () => {
    const id = backend.add('Saved chat', [{ role: 'user', content: 'hello from before' }])
    renderApp(`/c/${id}`)

    expect(await screen.findByRole('form', { name: 'Log in' })).toBeInTheDocument()
    expect(screen.getByTestId('location')).toHaveTextContent('/login')

    await fillLogin('admin@example.com', 'correct horse battery')

    expect(await screen.findByText('hello from before')).toBeInTheDocument()
    expect(screen.getByTestId('location')).toHaveTextContent(`/c/${id}`)
    expect(localStorage.getItem('nova-chat.token')).toBe('admin-token')
  })

  it('shows the server error for a wrong password and stays logged out', async () => {
    renderApp('/login')
    await fillLogin('admin@example.com', 'wrong password')

    expect(await screen.findByRole('alert')).toHaveTextContent('Incorrect email or password.')
    expect(localStorage.getItem('nova-chat.token')).toBeNull()
  })

  it('signs up a new account and starts a session', async () => {
    const user = userEvent.setup()
    renderApp('/register')
    const form = await screen.findByRole('form', { name: 'Sign up' })

    await user.type(within(form).getByLabelText('Email'), 'new@example.com')
    await user.type(within(form).getByLabelText('Password'), 'a long enough password')
    await user.click(within(form).getByRole('button', { name: 'Create account' }))

    expect(await screen.findByText('new@example.com')).toBeInTheDocument() // shown in the sidebar
    expect(backend.accounts.at(-1)?.email).toBe('new@example.com')
  })

  it('logs out and forgets the token', async () => {
    backend.signInAs('admin@example.com')
    const user = userEvent.setup()
    renderApp('/')

    await user.click(await screen.findByRole('button', { name: 'Log out' }))

    expect(await screen.findByRole('form', { name: 'Log in' })).toBeInTheDocument()
    expect(localStorage.getItem('nova-chat.token')).toBeNull()
  })

  it('returns to the login page when the saved token is no longer valid', async () => {
    localStorage.setItem('nova-chat.token', 'expired-token')
    renderApp('/')

    expect(await screen.findByRole('form', { name: 'Log in' })).toBeInTheDocument()
    expect(localStorage.getItem('nova-chat.token')).toBeNull()
  })

  it('hides Settings from regular users, and redirects them if they open it', async () => {
    backend.signInAs('user@example.com')
    renderApp('/settings')

    expect(await screen.findByRole('button', { name: 'Log out' })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /Settings/ })).not.toBeInTheDocument()
    expect(screen.getByTestId('location')).toHaveTextContent(/^\/$/)
  })

  it('lets an admin manage users, but not change their own role', async () => {
    backend.signInAs('admin@example.com')
    const user = userEvent.setup()
    renderApp('/settings')

    const me = await screen.findByRole('listitem', { name: 'admin@example.com' })
    expect(within(me).getByRole('combobox')).toBeDisabled()

    const other = screen.getByRole('listitem', { name: 'user@example.com' })
    await user.selectOptions(within(other).getByRole('combobox'), 'admin')

    await vi.waitFor(() => expect(backend.accounts[1].role).toBe('admin'))
  })
})
