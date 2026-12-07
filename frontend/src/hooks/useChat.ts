import { useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useRef, useState } from 'react'

import {
  StreamError,
  streamMessage,
  type ConversationDetail,
  type ModelChoice,
  type MessageStatus,
  type Role,
  type Source,
  type StoredMessage,
  type ToolActivity,
} from '../lib/api.ts'
import { queryKeys } from '../lib/queryKeys.ts'

/** A message as the UI renders it. `streaming` exists only on the client. */
export interface UiMessage {
  id: string
  role: Role
  content: string
  status: MessageStatus | 'streaming'
  error?: string | null
  /** Which model wrote an assistant message (shown under it). */
  model?: string | null
  provider?: string | null
  /** Documents and web pages this answer cites. */
  sources?: Source[] | null
  /** Tools the model used for this answer, in order. */
  toolCalls?: ToolActivity[] | null
}

export function toUiMessage({ tool_calls, ...message }: StoredMessage): UiMessage {
  return { ...message, id: String(message.id), toolCalls: tool_calls }
}

let localId = 0
const newLocalId = () => `local-${++localId}`

function isAbortError(error: unknown): boolean {
  return error instanceof DOMException && error.name === 'AbortError'
}

/**
 * Streaming lifecycle for one conversation.
 *
 * The server is the source of truth for history (loaded with TanStack Query).
 * This hook only holds the *in-flight* turn: the user's message plus the
 * assistant reply being streamed. When the turn finishes, it's merged into the
 * cached conversation, exactly as the server saved it.
 */
export function useChat(conversationId: string | undefined) {
  const queryClient = useQueryClient()
  const [pending, setPending] = useState<UiMessage[]>([])
  const [isStreaming, setIsStreaming] = useState(false)
  // A non-fatal problem with the latest answer (e.g. documents couldn't be searched).
  // Kept until the next message, since the reply itself is reloaded from the server.
  const [warning, setWarning] = useState<string | null>(null)
  const abortRef = useRef<AbortController | null>(null)

  // Abort any in-flight request if the user navigates away.
  useEffect(() => () => abortRef.current?.abort(), [])

  const send = useCallback(
    async (text: string, choice: ModelChoice, { useTools = false }: { useTools?: boolean } = {}) => {
      const content = text.trim()
      if (!conversationId || !content || !choice.model || abortRef.current) return

      const user: UiMessage = { id: newLocalId(), role: 'user', content, status: 'done' }
      let reply: UiMessage = {
        id: newLocalId(),
        role: 'assistant',
        content: '',
        status: 'streaming',
        ...choice,
      }
      const show = () => setPending([user, reply])
      show()
      setWarning(null)
      setIsStreaming(true)

      const controller = new AbortController()
      abortRef.current = controller
      // True once the server has saved the user's message (i.e. streaming began).
      let saved = false
      const markSaved = () => {
        if (saved) return
        saved = true
        // The server just saved the user's message and auto-title: refresh the sidebar.
        void queryClient.invalidateQueries({ queryKey: queryKeys.conversations })
      }

      try {
        const done = await streamMessage(
          conversationId,
          { content, use_tools: useTools, ...choice },
          {
            signal: controller.signal,
            onSources: (sources) => {
              markSaved()
              reply = { ...reply, sources: [...(reply.sources ?? []), ...sources] }
              show()
            },
            onToolCall: (call) => {
              markSaved()
              reply = { ...reply, toolCalls: [...(reply.toolCalls ?? []), call] }
              show()
            },
            onToolResult: (result) => {
              reply = {
                ...reply,
                toolCalls: (reply.toolCalls ?? []).map((c) => (c.id === result.id ? { ...c, ...result } : c)),
              }
              show()
            },
            onWarning: setWarning,
            onToken: (token) => {
              markSaved()
              reply = { ...reply, content: reply.content + token }
              show()
            },
          },
        )
        // The server keeps only the sources the answer cited; show that final list.
        reply = { ...reply, status: 'done', ...(done.sources && { sources: done.sources }) }
        saved = true
      } catch (error) {
        if (isAbortError(error)) {
          reply = { ...reply, status: 'stopped' }
          saved = true
        } else {
          const message = error instanceof Error ? error.message : 'Something went wrong'
          reply = { ...reply, status: 'error', error: message }
          saved ||= error instanceof StreamError
        }
      } finally {
        abortRef.current = null
        setIsStreaming(false)
      }

      if (!saved) {
        // The request failed before the server stored anything: keep it on screen.
        show()
        return
      }

      // Merge the finished turn into the cached conversation, then drop the local copy.
      const detailKey = queryKeys.conversation(conversationId)
      queryClient.setQueryData<ConversationDetail>(detailKey, (old) =>
        old ? { ...old, ...choice, messages: [...old.messages, ...[user, reply].map(toStored)] } : old,
      )
      setPending([])
      // Reload it from the server (e.g. to pick up the auto-generated title). The server
      // saves before sending `done`/`error`, so that's safe right away. A stopped reply
      // may still be saving, so then we only mark it stale and reload it next time.
      void queryClient.invalidateQueries({
        queryKey: detailKey,
        refetchType: reply.status === 'stopped' ? 'none' : 'active',
      })
      // The sidebar's titles and order changed.
      void queryClient.invalidateQueries({ queryKey: queryKeys.conversations })
    },
    [conversationId, queryClient],
  )

  const stop = useCallback(() => abortRef.current?.abort(), [])

  return { pending, isStreaming, warning, send, stop }
}

let tempId = -1
function toStored(message: UiMessage): StoredMessage {
  return {
    id: tempId--, // placeholder until the next refetch brings the real id
    role: message.role,
    content: message.content,
    model: message.model ?? null,
    provider: message.provider ?? null,
    status: message.status === 'streaming' ? 'done' : message.status,
    error: message.error ?? null,
    sources: message.sources ?? null,
    tool_calls: message.toolCalls ?? null,
    created_at: new Date().toISOString(),
  }
}
