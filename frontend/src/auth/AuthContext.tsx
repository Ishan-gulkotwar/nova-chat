import { useQuery, useQueryClient } from '@tanstack/react-query'
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from 'react'

import { api, type TokenResponse, type User } from '../lib/api.ts'
import { clearToken, getToken, onUnauthorized, setToken } from '../lib/authToken.ts'
import { queryKeys } from '../lib/queryKeys.ts'

interface AuthState {
  /** The logged-in user, or null when logged out. */
  user: User | null
  /** True while we check a saved token on page load. */
  isLoading: boolean
  isAdmin: boolean
  /** Store the token from /login or /register and start the session. */
  signIn: (response: TokenResponse) => void
  signOut: () => void
}

const AuthContext = createContext<AuthState | null>(null)

/** Holds who is logged in, and logs out everywhere when the API rejects the token. */
export function AuthProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient()
  const [hasToken, setHasToken] = useState(() => getToken() !== null)

  // On page load with a saved token, ask the server who we are (and whether the token still works).
  const me = useQuery({
    queryKey: queryKeys.me,
    queryFn: api.auth.me,
    enabled: hasToken,
    retry: false,
    staleTime: Infinity,
  })

  const signOut = useCallback(() => {
    clearToken()
    setHasToken(false)
    // Drop every cached response, so the next user never sees the previous user's chats.
    queryClient.clear()
  }, [queryClient])

  const signIn = useCallback(
    (response: TokenResponse) => {
      queryClient.clear()
      setToken(response.access_token)
      queryClient.setQueryData(queryKeys.me, response.user)
      setHasToken(true)
    },
    [queryClient],
  )

  // Any API call that gets a 401 (expired token, deactivated account) ends the session.
  useEffect(() => onUnauthorized(signOut), [signOut])

  const value = useMemo<AuthState>(() => {
    const user = hasToken ? (me.data ?? null) : null
    return {
      user,
      isLoading: hasToken && me.isPending,
      isAdmin: user?.role === 'admin',
      signIn,
      signOut,
    }
  }, [hasToken, me.data, me.isPending, signIn, signOut])

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}

// The hook lives next to its provider on purpose; fast refresh just reloads this file fully.
// eslint-disable-next-line react-refresh/only-export-components
export function useAuth(): AuthState {
  const context = useContext(AuthContext)
  if (!context) throw new Error('useAuth must be used inside <AuthProvider>')
  return context
}
