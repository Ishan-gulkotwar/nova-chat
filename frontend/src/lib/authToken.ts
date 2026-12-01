/**
 * Where the login token lives in the browser.
 *
 * We store the JWT in localStorage and send it in an `Authorization: Bearer`
 * header. Trade-off: unlike an httpOnly cookie, JavaScript can read it, so an
 * XSS bug could steal it. We reduce that risk by never rendering raw HTML
 * (React escapes text; react-markdown ignores HTML in model output) and by
 * keeping tokens short-lived. In return, it works across domains (Vercel
 * frontend + separately hosted API) without third-party-cookie problems.
 */

const STORAGE_KEY = 'nova-chat.token'

// localStorage can throw (e.g. some private-browsing modes). Only then do we fall back
// to keeping the token in memory (it's lost on reload, but the app still works).
let memoryToken: string | null = null

export function getToken(): string | null {
  try {
    return localStorage.getItem(STORAGE_KEY)
  } catch {
    return memoryToken
  }
}

export function setToken(token: string): void {
  try {
    localStorage.setItem(STORAGE_KEY, token)
  } catch {
    memoryToken = token
  }
}

export function clearToken(): void {
  memoryToken = null
  try {
    localStorage.removeItem(STORAGE_KEY)
  } catch {
    // nothing stored
  }
}

type Listener = () => void
const unauthorizedListeners = new Set<Listener>()

/** Called when the API rejects our token (expired, revoked, user deactivated). */
export function onUnauthorized(listener: Listener): () => void {
  unauthorizedListeners.add(listener)
  return () => unauthorizedListeners.delete(listener)
}

export function notifyUnauthorized(): void {
  clearToken()
  unauthorizedListeners.forEach((listener) => listener())
}
