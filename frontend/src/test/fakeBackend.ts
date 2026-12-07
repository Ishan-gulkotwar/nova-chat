/**
 * An in-memory stand-in for the FastAPI backend, installed as `fetch`.
 * Lets UI tests exercise real flows (create chat, stream, rename, delete, search)
 * without a server.
 */
import { vi } from 'vitest'

import type {
  ConversationDetail,
  DocumentInfo,
  ModelsResponse,
  Provider,
  Source,
  StoredMessage,
  User,
} from '../lib/api.ts'

const encoder = new TextEncoder()
const token = (content: string) => `event: token\ndata: ${JSON.stringify({ content })}\n\n`

export interface StreamPlan {
  chunks: string[]
  /** Keep the stream open after the chunks, until the request is aborted. */
  keepOpen?: boolean
  /** End with an `error` event instead of `done`. */
  error?: string
}

interface FakeAccount extends User {
  password: string
  token: string
}

const TOKEN_STORAGE_KEY = 'nova-chat.token'

export class FakeBackend {
  accounts: FakeAccount[] = [
    {
      id: 'u-admin',
      email: 'admin@example.com',
      name: 'Ada',
      role: 'admin',
      is_active: true,
      created_at: '2026-01-01T00:00:00Z',
      password: 'correct horse battery',
      token: 'admin-token',
    },
    {
      id: 'u-user',
      email: 'user@example.com',
      name: '',
      role: 'user',
      is_active: true,
      created_at: '2026-01-02T00:00:00Z',
      password: 'correct horse battery',
      token: 'user-token',
    },
  ]
  conversations = new Map<string, ConversationDetail>()
  /** Documents per conversation. New uploads are "processing" until listed once, then "ready". */
  documents = new Map<string, DocumentInfo[]>()
  /** If set, the next answer's stream starts with this warning event. */
  streamWarning: string | null = null
  /** When the request has use_tools, the answer "uses" these tools first (a web search by default). */
  toolPlan: { name: string; arguments: Record<string, unknown>; ok: boolean; summary: string }[] = [
    {
      name: 'web_search',
      arguments: { query: 'nova launch date' },
      ok: true,
      summary: 'Searched "nova launch date" · 1 results',
    },
  ]
  modelsResponse: ModelsResponse = {
    models: [
      { id: 'llama3.2:latest', name: 'llama3.2', provider: 'ollama', provider_name: 'Ollama', size_bytes: 1 },
      {
        id: 'llama-3.3-70b',
        name: 'llama-3.3-70b',
        provider: 'groq1',
        provider_name: 'Groq',
        size_bytes: null,
      },
    ],
    errors: [],
  }
  providers: Provider[] = [
    {
      id: 'ollama',
      kind: 'ollama',
      name: 'Ollama',
      base_url: 'http://localhost:11434',
      enabled: true,
      has_api_key: false,
      api_key_hint: null,
      builtin: true,
    },
  ]
  streamPlan: StreamPlan = { chunks: ['Hello, ', '**world**'] }
  requests: { method: string; path: string; body: unknown }[] = []
  private nextId = 1
  private clock = Date.UTC(2026, 0, 1)

  /** Seed a saved conversation. */
  add(title: string, messages: Pick<StoredMessage, 'role' | 'content'>[] = [], systemPrompt = '') {
    const id = `c${this.nextId++}`
    this.conversations.set(id, {
      id,
      title,
      model: 'llama3.2:latest',
      provider: 'ollama',
      system_prompt: systemPrompt,
      created_at: this.now(),
      updated_at: this.now(),
      messages: messages.map((m) => this.message(m.role, m.content)),
    })
    return id
  }

  /** Start the test already logged in, like a returning user with a saved token. */
  signInAs(email: 'admin@example.com' | 'user@example.com') {
    localStorage.setItem(TOKEN_STORAGE_KEY, this.accounts.find((a) => a.email === email)!.token)
  }

  private publicUser({ password: _p, token: _t, ...user }: FakeAccount): User {
    return user
  }

  private session(token: string) {
    return Response.json({
      access_token: token,
      token_type: 'bearer',
      expires_in: 3600,
      user: this.publicUser(this.accounts.find((a) => a.token === token)!),
    })
  }

  install() {
    const fetchMock = vi.fn((input: RequestInfo | URL, init: RequestInit = {}) =>
      Promise.resolve(this.handle(input.toString(), init)),
    )
    vi.stubGlobal('fetch', fetchMock)
    return fetchMock
  }

  private now() {
    this.clock += 1000
    return new Date(this.clock).toISOString()
  }

  private message(role: StoredMessage['role'], content: string, status: StoredMessage['status'] = 'done') {
    return {
      id: this.nextId++,
      role,
      content,
      model: null,
      provider: null,
      status,
      error: null,
      created_at: this.now(),
    }
  }

  private summary({ messages: _messages, ...conversation }: ConversationDetail) {
    return conversation
  }

  private handle(url: string, init: RequestInit): Response {
    const { pathname, searchParams } = new URL(url, 'http://test')
    const method = init.method ?? 'GET'
    const isUpload = init.body instanceof FormData
    const body =
      init.body && !isUpload ? (JSON.parse(String(init.body)) as Record<string, string>) : undefined
    this.requests.push({ method, path: pathname, body })

    if (pathname === '/api/health') return Response.json({ status: 'ok', version: '0.5.0' })

    // ---- Auth (public) ----
    if (pathname === '/api/auth/login') {
      const account = this.accounts.find((a) => a.email === body?.email?.toLowerCase())
      if (!account || account.password !== body?.password) {
        return Response.json({ detail: 'Incorrect email or password.' }, { status: 401 })
      }
      return this.session(account.token)
    }
    if (pathname === '/api/auth/register') {
      if (this.accounts.some((a) => a.email === body?.email?.toLowerCase())) {
        return Response.json({ detail: 'An account with this email already exists.' }, { status: 409 })
      }
      const account: FakeAccount = {
        id: `u${this.nextId++}`,
        email: body!.email.toLowerCase(),
        name: body?.name ?? '',
        role: this.accounts.length === 0 ? 'admin' : 'user',
        is_active: true,
        created_at: this.now(),
        password: body!.password,
        token: `token-${this.nextId++}`,
      }
      this.accounts.push(account)
      return this.session(account.token)
    }

    // ---- Everything else needs a valid token ----
    const token = new Headers(init.headers).get('Authorization')?.replace('Bearer ', '')
    const caller = this.accounts.find((a) => a.token === token && a.is_active)
    if (!caller)
      return Response.json({ detail: 'Your session has expired. Please log in again.' }, { status: 401 })

    if (pathname === '/api/auth/me') return Response.json(this.publicUser(caller))
    if (pathname === '/api/users' && method === 'GET')
      return Response.json(this.accounts.map((a) => this.publicUser(a)))
    const userMatch = pathname.match(/^\/api\/users\/([^/]+)$/)
    if (userMatch && method === 'PATCH') {
      const account = this.accounts.find((a) => a.id === userMatch[1])!
      Object.assign(account, body)
      return Response.json(this.publicUser(account))
    }
    if (pathname === '/api/models') return Response.json(this.modelsResponse)
    if (pathname === '/api/tools') {
      return Response.json([
        { name: 'calculator', description: 'math' },
        { name: 'current_time', description: 'time' },
        { name: 'read_web_page', description: 'read' },
        { name: 'web_search', description: 'search' },
      ])
    }
    if (pathname.startsWith('/api/providers')) return this.handleProviders(pathname, method, body)

    if (pathname === '/api/conversations' && method === 'GET') {
      const q = searchParams.get('q')?.toLowerCase()
      const list = [...this.conversations.values()]
        .filter(
          (c) =>
            !q ||
            c.title.toLowerCase().includes(q) ||
            c.messages.some((m) => m.content.toLowerCase().includes(q)),
        )
        .sort((a, b) => b.updated_at.localeCompare(a.updated_at))
        .map((c) => this.summary(c))
      return Response.json(list)
    }
    if (pathname === '/api/conversations' && method === 'POST') {
      const id = this.add(body?.title ?? 'New chat', [], body?.system_prompt ?? '')
      return Response.json(this.summary(this.conversations.get(id)!), { status: 201 })
    }

    const docsMatch = pathname.match(/^\/api\/conversations\/([^/]+)\/documents(?:\/([^/]+))?$/)
    if (docsMatch) return this.handleDocuments(docsMatch[1], docsMatch[2], method, init.body)

    const match = pathname.match(/^\/api\/conversations\/([^/]+)(\/messages\/stream)?$/)
    const conversation = match ? this.conversations.get(match[1]) : undefined
    if (!match || !conversation) return Response.json({ detail: 'Conversation not found' }, { status: 404 })

    if (match[2]) return this.stream(conversation, body!, init.signal ?? undefined)
    if (method === 'GET') return Response.json(conversation)
    if (method === 'PATCH') {
      Object.assign(conversation, body, { updated_at: this.now() })
      return Response.json(this.summary(conversation))
    }
    if (method === 'DELETE') {
      this.conversations.delete(conversation.id)
      return new Response(null, { status: 204 })
    }
    return new Response('not found', { status: 404 })
  }

  private handleDocuments(
    chatId: string,
    docId: string | undefined,
    method: string,
    body: unknown,
  ): Response {
    if (!this.conversations.has(chatId))
      return Response.json({ detail: 'Conversation not found' }, { status: 404 })
    const docs = this.documents.get(chatId) ?? []
    this.documents.set(chatId, docs)
    if (method === 'GET') {
      const snapshot = docs.map((d) => ({ ...d }))
      for (const d of docs)
        if (d.status === 'processing') Object.assign(d, { status: 'ready', chunk_count: 4 })
      return Response.json(snapshot)
    }
    if (method === 'POST') {
      const file = (body as FormData).get('file') as File
      if (!/\.(pdf|txt|md|markdown)$/i.test(file.name)) {
        return Response.json(
          { detail: 'Unsupported file type. Upload PDF, TXT or Markdown files.' },
          { status: 415 },
        )
      }
      const doc: DocumentInfo = {
        id: `d${this.nextId++}`,
        filename: file.name,
        size_bytes: file.size,
        status: 'processing',
        error: null,
        chunk_count: 0,
        created_at: this.now(),
      }
      docs.push(doc)
      return Response.json(doc, { status: 201 })
    }
    if (method === 'DELETE') {
      this.documents.set(
        chatId,
        docs.filter((d) => d.id !== docId),
      )
      return new Response(null, { status: 204 })
    }
    return new Response('not found', { status: 404 })
  }

  private handleProviders(pathname: string, method: string, body?: Record<string, unknown>): Response {
    const [, , , id, action] = pathname.split('/') // "", "api", "providers", id?, action?
    if (!id && method === 'GET') return Response.json(this.providers)
    if (!id && method === 'POST') {
      const key = body?.api_key as string | undefined
      const created: Provider = {
        id: `p${this.nextId++}`,
        kind: body!.kind as Provider['kind'],
        name: body!.name as string,
        base_url: body!.base_url as string,
        enabled: true,
        has_api_key: Boolean(key),
        api_key_hint: key ? `…${key.slice(-4)}` : null, // like the server: never the key itself
        builtin: false,
      }
      this.providers.push(created)
      return Response.json(created, { status: 201 })
    }
    const provider = this.providers.find((p) => p.id === id)
    if (!provider) return Response.json({ detail: 'Provider not found' }, { status: 404 })
    if (action === 'test') {
      return Response.json(
        provider.has_api_key || provider.builtin
          ? { ok: true, model_count: 3, error: null }
          : { ok: false, model_count: 0, error: `${provider.name} rejected the API key (401)` },
      )
    }
    if (method === 'PATCH') {
      const { api_key: key, ...rest } = body ?? {}
      Object.assign(provider, rest)
      if (typeof key === 'string') {
        provider.has_api_key = key.length > 0
        provider.api_key_hint = key ? `…${key.slice(-4)}` : null
      }
      return Response.json(provider)
    }
    if (method === 'DELETE') {
      this.providers = this.providers.filter((p) => p !== provider)
      return new Response(null, { status: 204 })
    }
    return new Response('not found', { status: 404 })
  }

  private stream(
    conversation: ConversationDetail,
    request: Record<string, unknown>,
    signal?: AbortSignal,
  ): Response {
    const plan = this.streamPlan
    const content = String(request.content)
    const readyDocs = (this.documents.get(conversation.id) ?? []).filter((d) => d.status === 'ready')
    const sources: Source[] = readyDocs.map((d, i) => ({
      index: i + 1,
      document_id: d.id,
      filename: d.filename,
      page: 2,
      snippet: 'The launch date is March 14.',
      score: 0.9,
    }))
    const sse = (event: string, data: unknown) => `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`
    let preamble =
      (this.streamWarning ? sse('warning', { message: this.streamWarning }) : '') +
      (sources.length ? sse('sources', { sources }) : '')
    const toolCalls = request.use_tools ? this.toolPlan.map((step, i) => ({ id: `tc${i}`, ...step })) : []
    for (const call of toolCalls) {
      preamble += sse('tool_call', { id: call.id, name: call.name, arguments: call.arguments })
      if (call.name === 'web_search' && call.ok) {
        const web: Source = {
          index: sources.length + 1,
          kind: 'web',
          title: 'Nova launch announcement',
          url: 'https://news.example.com/nova',
          snippet: 'Nova launches March 14.',
        }
        sources.push(web)
        preamble += sse('sources', { sources: [web] })
      }
      preamble += sse('tool_result', { id: call.id, name: call.name, ok: call.ok, summary: call.summary })
    }
    this.streamWarning = null
    conversation.messages.push(this.message('user', content))
    Object.assign(conversation, { model: String(request.model), provider: String(request.provider) })
    if (conversation.title === 'New chat') conversation.title = content
    conversation.updated_at = this.now()

    // Like the real server, a finished answer keeps only the sources it cites as [n].
    const answer = plan.chunks.join('')
    const cited = new Set([...answer.matchAll(/\[(\d+)\]/g)].map((m) => Number(m[1])))
    const final = plan.error ? sources : sources.filter((s) => cited.has(s.index))

    const body = new ReadableStream<Uint8Array>({
      start(controller) {
        if (preamble) controller.enqueue(encoder.encode(preamble))
        for (const chunk of plan.chunks) controller.enqueue(encoder.encode(token(chunk)))
        if (plan.keepOpen) {
          // Like a real browser: aborting the request errors the body stream.
          signal?.addEventListener('abort', () =>
            controller.error(new DOMException('The operation was aborted.', 'AbortError')),
          )
          return
        }
        const end = plan.error
          ? `event: error\ndata: ${JSON.stringify({ message: plan.error })}\n\n`
          : sse('done', { message_id: 1, sources: final })
        controller.enqueue(encoder.encode(end))
        controller.close()
      },
    })
    // Saved like the real server does: a failed reply keeps its status and error.
    const reply = this.message('assistant', answer, plan.error ? 'error' : 'done')
    conversation.messages.push({
      ...reply,
      model: String(request.model),
      provider: String(request.provider),
      error: plan.error ?? null,
      sources: final.length ? final : null,
      tool_calls: toolCalls.length ? toolCalls : null,
    })
    return new Response(body, { status: 200, headers: { 'Content-Type': 'text/event-stream' } })
  }
}
