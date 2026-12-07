import { useMutation } from '@tanstack/react-query'
import { useState, type FormEvent } from 'react'
import { Link } from 'react-router'

import { useAuth } from '../auth/AuthContext.tsx'
import { api } from '../lib/api.ts'

const inputClass =
  'w-full rounded-lg border border-zinc-700 bg-zinc-950 px-3 py-2 text-sm outline-none focus:border-indigo-500'

/** Login and sign-up share one form; `mode` switches between them. */
export function AuthPage({ mode }: { mode: 'login' | 'register' }) {
  const { signIn } = useAuth()
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [name, setName] = useState('')
  const isRegister = mode === 'register'

  const submit = useMutation({
    mutationFn: () =>
      isRegister ? api.auth.register({ email, password, name }) : api.auth.login({ email, password }),
    onSuccess: signIn,
  })

  function handleSubmit(event: FormEvent) {
    event.preventDefault()
    submit.mutate()
  }

  return (
    <main className="flex min-h-full flex-1 items-center justify-center p-6">
      <form
        onSubmit={handleSubmit}
        aria-label={isRegister ? 'Sign up' : 'Log in'}
        className="w-full max-w-sm space-y-4 rounded-2xl border border-zinc-800 bg-zinc-900 p-8"
      >
        <div className="space-y-1">
          <h1 className="text-2xl font-semibold tracking-tight">Nova Chat</h1>
          <p className="text-sm text-zinc-400">{isRegister ? 'Create your account' : 'Log in to continue'}</p>
        </div>

        {isRegister && (
          <label className="block space-y-1 text-sm">
            <span className="text-zinc-400">Name (optional)</span>
            <input
              value={name}
              onChange={(e) => setName(e.target.value)}
              maxLength={100}
              className={inputClass}
            />
          </label>
        )}
        <label className="block space-y-1 text-sm">
          <span className="text-zinc-400">Email</span>
          <input
            type="email"
            required
            autoComplete="email"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            className={inputClass}
          />
        </label>
        <label className="block space-y-1 text-sm">
          <span className="text-zinc-400">Password</span>
          <input
            type="password"
            required
            minLength={isRegister ? 8 : 1}
            maxLength={128}
            autoComplete={isRegister ? 'new-password' : 'current-password'}
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            aria-describedby={isRegister ? 'password-hint' : undefined}
            className={inputClass}
          />
        </label>
        {isRegister && (
          <p id="password-hint" className="-mt-3 text-xs text-zinc-500">
            At least 8 characters.
          </p>
        )}

        {submit.error && (
          <p role="alert" className="text-sm text-red-400">
            {submit.error.message}
          </p>
        )}

        <button
          type="submit"
          disabled={submit.isPending}
          className="w-full rounded-lg bg-indigo-600 py-2 text-sm font-medium hover:bg-indigo-500 disabled:opacity-50"
        >
          {submit.isPending ? 'Please wait…' : isRegister ? 'Create account' : 'Log in'}
        </button>

        <p className="text-center text-sm text-zinc-400">
          {isRegister ? 'Already have an account? ' : 'New here? '}
          <Link to={isRegister ? '/login' : '/register'} className="text-indigo-400 hover:underline">
            {isRegister ? 'Log in' : 'Create an account'}
          </Link>
        </p>
      </form>
    </main>
  )
}
