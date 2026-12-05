/**
 * TanStack Query cache keys in one place, so a mutation can't invalidate a
 * key that's spelled slightly differently from the query that uses it.
 */
export const queryKeys = {
  health: ['health'] as const,
  me: ['me'] as const,
  users: ['users'] as const,
  models: ['models'] as const,
  providers: ['providers'] as const,
  tools: ['tools'] as const,
  conversations: ['conversations'] as const,
  conversationList: (q: string) => ['conversations', 'list', q] as const,
  conversation: (id: string) => ['conversation', id] as const,
  documents: (conversationId: string) => ['documents', conversationId] as const,
}
