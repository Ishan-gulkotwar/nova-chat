/**
 * Typed HTTP client for the Nova Chat backend.
 *
 * Every backend call goes through `request()` or `streamMessage()`, so error
 * handling, the base URL and the auth header live in one place.
 */

import { getToken, notifyUnauthorized } from './authToken.ts'
import { readSSE } from './sse.ts'

const API_BASE_URL = import.meta.env.VITE_API_BASE_URL ?? ''

/** Thrown for any non-2xx response. */
export class ApiError extends Error {
  readonly status: number

  constructor(status: number, message: string) {
    super(message)
    this.name = 'ApiError'
    this.status = status
  }
}

/**
 * Thrown when a reply fails *after* streaming started (an `error` event, or the
 * connection dropping). By then the server has saved the user's message.
 */
export class StreamError extends ApiError {
  constructor(message: string) {
    super(502, message)
    this.name = 'StreamError'
  }
}

/** Pull FastAPI's `{"detail": "..."}` message out of an error response, if there is one. */
async function errorFromResponse(response: Response): Promise<ApiError> {
  let message = `Request failed: ${response.status} ${response.statusText}`
  try {
    const body: unknown = await response.json()
    if (body && typeof body === 'object' && 'detail' in body && typeof body.detail === 'string') {
      message = body.detail
    }
  } catch {
    // Body wasn't JSON; keep the generic message.
  }
  return new ApiError(response.status, message)
}

function authHeader(): Record<string, string> {
  const token = getToken()
  return token ? { Authorization: `Bearer ${token}` } : {}
}

/**
 * A 401 on a normal request means our token is no longer valid: log out.
 * (Login itself answers 401 for a wrong password, so it opts out.)
 */
async function checkResponse(response: Response, { isLogin = false } = {}): Promise<void> {
  if (response.ok) return
  if (response.status === 401 && !isLogin) notifyUnauthorized()
  throw await errorFromResponse(response)
}

async function request<T>(path: string, init?: RequestInit, options?: { isLogin?: boolean }): Promise<T> {
  const response = await fetch(`${API_BASE_URL}${path}`, {
    ...init,
    headers: {
      Accept: 'application/json',
      // FormData (file uploads) sets its own multipart Content-Type with a boundary.
      ...(init?.body && !(init.body instanceof FormData) ? { 'Content-Type': 'application/json' } : {}),
      ...authHeader(),
      ...init?.headers,
    },
  })
  await checkResponse(response, options)
  if (response.status === 204) return undefined as T
  return (await response.json()) as T
}

// ---- Types (mirror backend/app/schemas.py) ----

export interface HealthResponse {
  status: 'ok'
  version: string
}

/** A model is identified by (provider, id): the same id can exist on two providers. */
export interface ModelInfo {
  id: string
  name: string
  provider: string
  provider_name: string
  size_bytes: number | null
}

export interface ModelsResponse {
  models: ModelInfo[]
  /** Providers that couldn't list their models (e.g. Ollama not running, bad API key). */
  errors: { provider: string; provider_name: string; message: string }[]
}

/** Which model to use, and through which configured provider. */
export interface ModelChoice {
  provider: string
  model: string
}

export type ProviderKind = 'ollama' | 'openai' | 'anthropic'

/** A configured provider. The API never returns the key itself, only a hint like "…9f2c". */
export interface Provider {
  id: string
  kind: ProviderKind
  name: string
  base_url: string
  enabled: boolean
  has_api_key: boolean
  api_key_hint: string | null
  builtin: boolean
}

export interface ProviderCreate {
  kind: Exclude<ProviderKind, 'ollama'>
  name: string
  base_url: string
  api_key?: string
}

/** Send `api_key: ''` to remove the saved key. */
export type ProviderUpdate = Partial<Pick<Provider, 'name' | 'base_url' | 'enabled'>> & { api_key?: string }

export interface ProviderTestResult {
  ok: boolean
  model_count: number
  error: string | null
}

export type Role = 'system' | 'user' | 'assistant'
export type MessageStatus = 'done' | 'stopped' | 'error'

export interface Conversation {
  id: string
  title: string
  model: string | null
  provider: string | null
  system_prompt: string
  created_at: string
  updated_at: string
}

/**
 * Something an answer was based on: a document excerpt, or (with tools) a web page or
 * search result. `index` matches the [1], [2] citations in the text.
 */
export interface Source {
  index: number
  snippet: string
  kind?: 'document' | 'web'
  // documents
  document_id?: string
  filename?: string
  page?: number | null
  score?: number
  // web
  title?: string
  url?: string
}

/** One tool the model used while answering. `ok` is undefined while it's still running. */
export interface ToolActivity {
  id: string
  name: string
  arguments: Record<string, unknown>
  ok?: boolean
  summary?: string
}

export interface ToolInfo {
  name: string
  description: string
}

export interface StoredMessage {
  id: number
  role: Role
  content: string
  model: string | null
  provider: string | null
  status: MessageStatus
  error: string | null
  sources?: Source[] | null
  tool_calls?: ToolActivity[] | null
  created_at: string
}

export type DocumentStatus = 'processing' | 'ready' | 'error'

export interface DocumentInfo {
  id: string
  filename: string
  size_bytes: number
  status: DocumentStatus
  error: string | null
  chunk_count: number
  created_at: string
}

export interface ConversationDetail extends Conversation {
  messages: StoredMessage[]
}

export interface ConversationCreate {
  title?: string
  model?: string
  provider?: string
  system_prompt?: string
}

export type ConversationUpdate = Partial<Pick<Conversation, 'title' | 'model' | 'provider' | 'system_prompt'>>

export type UserRole = 'admin' | 'user'

export interface User {
  id: string
  email: string
  name: string
  role: UserRole
  is_active: boolean
  created_at: string
}

export interface TokenResponse {
  access_token: string
  token_type: 'bearer'
  expires_in: number
  user: User
}

export interface Credentials {
  email: string
  password: string
}

// ---- Endpoints ----

export const api = {
  health: () => request<HealthResponse>('/api/health'),

  auth: {
    login: (body: Credentials) =>
      request<TokenResponse>(
        '/api/auth/login',
        { method: 'POST', body: JSON.stringify(body) },
        { isLogin: true },
      ),
    register: (body: Credentials & { name?: string }) =>
      request<TokenResponse>(
        '/api/auth/register',
        { method: 'POST', body: JSON.stringify(body) },
        { isLogin: true },
      ),
    me: () => request<User>('/api/auth/me'),
  },

  users: {
    list: () => request<User[]>('/api/users'),
    update: (id: string, body: Partial<Pick<User, 'role' | 'is_active'>>) =>
      request<User>(`/api/users/${id}`, { method: 'PATCH', body: JSON.stringify(body) }),
  },
  models: () => request<ModelsResponse>('/api/models'),
  tools: () => request<ToolInfo[]>('/api/tools'),

  providers: {
    list: () => request<Provider[]>('/api/providers'),
    create: (body: ProviderCreate) =>
      request<Provider>('/api/providers', { method: 'POST', body: JSON.stringify(body) }),
    update: (id: string, body: ProviderUpdate) =>
      request<Provider>(`/api/providers/${id}`, { method: 'PATCH', body: JSON.stringify(body) }),
    remove: (id: string) => request<void>(`/api/providers/${id}`, { method: 'DELETE' }),
    test: (id: string) => request<ProviderTestResult>(`/api/providers/${id}/test`, { method: 'POST' }),
  },

  conversations: {
    list: (q?: string) =>
      request<Conversation[]>(`/api/conversations${q ? `?${new URLSearchParams({ q })}` : ''}`),
    get: (id: string) => request<ConversationDetail>(`/api/conversations/${id}`),
    create: (body: ConversationCreate) =>
      request<Conversation>('/api/conversations', { method: 'POST', body: JSON.stringify(body) }),
    update: (id: string, body: ConversationUpdate) =>
      request<Conversation>(`/api/conversations/${id}`, { method: 'PATCH', body: JSON.stringify(body) }),
    remove: (id: string) => request<void>(`/api/conversations/${id}`, { method: 'DELETE' }),
  },

  documents: {
    list: (conversationId: string) =>
      request<DocumentInfo[]>(`/api/conversations/${conversationId}/documents`),
    upload: (conversationId: string, file: File) => {
      const form = new FormData()
      form.append('file', file)
      return request<DocumentInfo>(`/api/conversations/${conversationId}/documents`, {
        method: 'POST',
        body: form,
      })
    },
    remove: (conversationId: string, documentId: string) =>
      request<void>(`/api/conversations/${conversationId}/documents/${documentId}`, { method: 'DELETE' }),
  },
}

/**
 * Send a message to a conversation and stream the reply. Calls `onToken` for
 * each chunk and resolves when the server sends `done`, with the final sources.
 *
 * Pass an AbortSignal to support a Stop button: aborting closes the HTTP
 * connection, the backend notices, saves the partial reply and stops the model.
 * An aborted stream rejects with a DOMException named "AbortError".
 */
export interface StreamHandlers {
  onToken: (text: string) => void
  /** Citations to add: document excerpts first, then web pages/results as tools return them. */
  onSources?: (sources: Source[]) => void
  /** The model started using a tool. */
  onToolCall?: (call: ToolActivity) => void
  /** A tool finished (successfully or not). */
  onToolResult?: (result: Required<Pick<ToolActivity, 'id' | 'name' | 'ok' | 'summary'>>) => void
  /** A non-fatal problem, e.g. documents couldn't be searched; the answer continues. */
  onWarning?: (message: string) => void
  signal?: AbortSignal
}

/** What the server says when a reply is finished and saved. */
export interface StreamDone {
  /** The final citations: only those the answer actually cites (absent from older servers). */
  sources?: Source[]
}

export async function streamMessage(
  conversationId: string,
  body: { content: string; use_tools?: boolean } & ModelChoice,
  { onToken, onSources, onWarning, onToolCall, onToolResult, signal }: StreamHandlers,
): Promise<StreamDone> {
  // EventSource only supports GET, so we POST with fetch and parse the SSE stream ourselves.
  const response = await fetch(`${API_BASE_URL}/api/conversations/${conversationId}/messages/stream`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream', ...authHeader() },
    body: JSON.stringify(body),
    signal,
  })
  await checkResponse(response)
  if (!response.body) throw new ApiError(500, 'Response has no body to stream')

  for await (const event of readSSE(response.body)) {
    const data = JSON.parse(event.data) as Record<string, unknown>
    if (event.event === 'token') onToken(String(data.content ?? ''))
    else if (event.event === 'sources') onSources?.((data.sources as Source[] | undefined) ?? [])
    else if (event.event === 'warning') onWarning?.(String(data.message ?? ''))
    else if (event.event === 'tool_call') onToolCall?.(data as unknown as ToolActivity)
    else if (event.event === 'tool_result')
      onToolResult?.(data as unknown as Required<Pick<ToolActivity, 'id' | 'name' | 'ok' | 'summary'>>)
    else if (event.event === 'error') throw new StreamError(String(data.message ?? 'Unknown error'))
    else if (event.event === 'done')
      return { sources: Array.isArray(data.sources) ? (data.sources as Source[]) : undefined }
  }
  // The stream ended without `done`: the connection dropped mid-reply.
  throw new StreamError('The connection closed before the reply finished.')
}
