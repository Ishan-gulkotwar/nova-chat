import { Navigate, Route, Routes, useLocation, useParams } from 'react-router'

import { AuthProvider, useAuth } from './auth/AuthContext.tsx'
import { Sidebar } from './components/Sidebar.tsx'
import { WakeUpNotice } from './components/WakeUpNotice.tsx'
import { AuthPage } from './pages/AuthPage.tsx'
import { ChatPage } from './pages/ChatPage.tsx'
import { SettingsPage } from './pages/SettingsPage.tsx'

/**
 * Re-mount the chat page whenever the URL's chat id changes, so no state
 * (pending messages, a half-typed system prompt) leaks from one chat into another.
 */
function ConversationRoute() {
  const { conversationId } = useParams()
  return <ChatPage key={conversationId} />
}

/** Logged out: only the login/sign-up pages. Anything else redirects to /login. */
function PublicRoutes() {
  const location = useLocation()
  return (
    <Routes>
      <Route path="/login" element={<AuthPage mode="login" />} />
      <Route path="/register" element={<AuthPage mode="register" />} />
      <Route path="*" element={<Navigate to="/login" replace state={{ from: location.pathname }} />} />
    </Routes>
  )
}

function PrivateRoutes() {
  const location = useLocation()
  const { isAdmin } = useAuth()
  // After logging in, go back to the page the user originally asked for.
  const from = (location.state as { from?: string } | null)?.from ?? '/'
  return (
    <div className="flex h-full">
      <Sidebar />
      <Routes>
        <Route path="/" element={<ChatPage key="new" />} />
        <Route path="/c/:conversationId" element={<ConversationRoute />} />
        <Route path="/settings" element={isAdmin ? <SettingsPage /> : <Navigate to="/" replace />} />
        <Route path="/login" element={<Navigate to={from} replace />} />
        <Route path="/register" element={<Navigate to="/" replace />} />
        <Route path="*" element={<ChatPage key="new" />} />
      </Routes>
    </div>
  )
}

function Gate() {
  const { user, isLoading } = useAuth()
  if (isLoading) {
    return <p className="flex h-full items-center justify-center text-sm text-zinc-500">Loading…</p>
  }
  return user ? <PrivateRoutes /> : <PublicRoutes />
}

export default function App() {
  return (
    <AuthProvider>
      <WakeUpNotice />
      <Gate />
    </AuthProvider>
  )
}
