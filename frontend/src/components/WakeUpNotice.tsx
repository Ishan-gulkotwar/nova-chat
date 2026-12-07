import { useQuery } from '@tanstack/react-query'
import { useEffect, useState } from 'react'

import { api } from '../lib/api.ts'
import { queryKeys } from '../lib/queryKeys.ts'

/** How long the backend may take to answer before we explain the wait. */
export const SLOW_AFTER_MS = 3000

/**
 * Free hosting puts the backend to sleep when nobody uses it, and the first
 * request then takes up to a minute while it starts. Without a word of
 * explanation that looks like a broken site, so say what's happening.
 */
export function WakeUpNotice({ slowAfterMs = SLOW_AFTER_MS }: { slowAfterMs?: number }) {
  const health = useQuery({ queryKey: queryKeys.health, queryFn: api.health, retry: false })
  const [slow, setSlow] = useState(false)

  useEffect(() => {
    if (!health.isPending) return
    const timer = setTimeout(() => setSlow(true), slowAfterMs)
    return () => clearTimeout(timer)
  }, [health.isPending, slowAfterMs])

  if (!health.isPending || !slow) return null
  return (
    <div
      role="status"
      className="fixed inset-x-0 top-0 z-50 bg-amber-500/15 px-4 py-2 text-center text-sm text-amber-200 backdrop-blur"
    >
      Waking up the server… The demo runs on free hosting, which sleeps when idle, so this can take up to a
      minute.
    </div>
  )
}
