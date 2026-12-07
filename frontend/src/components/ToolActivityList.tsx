import type { ToolActivity } from '../lib/api.ts'

const TOOL_LABELS: Record<string, { icon: string; running: string }> = {
  calculator: { icon: '🧮', running: 'Calculating' },
  current_time: { icon: '🕐', running: 'Checking the time' },
  web_search: { icon: '🔎', running: 'Searching the web' },
  read_web_page: { icon: '📄', running: 'Reading a web page' },
}

function describe(call: ToolActivity): string {
  const label = TOOL_LABELS[call.name]
  if (call.ok === undefined) {
    const detail =
      call.arguments.query ?? call.arguments.url ?? call.arguments.expression ?? call.arguments.timezone
    return `${label?.running ?? `Using ${call.name}`}${detail ? `: ${String(detail)}` : ''}…`
  }
  return call.summary ?? call.name
}

/** The tools the model used for an answer, shown above it. Each one expands to its exact arguments. */
export function ToolActivityList({ calls }: { calls: ToolActivity[] }) {
  return (
    <ul aria-label="Tool activity" className="space-y-1">
      {calls.map((call) => {
        const status = call.ok === undefined ? 'running' : call.ok ? 'done' : 'failed'
        return (
          <li key={call.id} data-status={status}>
            <details className="rounded-lg border border-zinc-800 bg-zinc-900/60 text-xs">
              <summary
                className={`flex cursor-pointer list-none items-center gap-2 px-3 py-1.5 ${
                  status === 'failed' ? 'text-red-300' : 'text-zinc-300'
                }`}
              >
                <span aria-hidden="true">{TOOL_LABELS[call.name]?.icon ?? '🔧'}</span>
                <span className={status === 'running' ? 'animate-pulse' : ''}>{describe(call)}</span>
                {status === 'failed' && <span className="text-red-400">(failed)</span>}
              </summary>
              <pre className="overflow-x-auto border-t border-zinc-800 px-3 py-2 text-zinc-400">
                {call.name}({JSON.stringify(call.arguments, null, 2)})
              </pre>
            </details>
          </li>
        )
      })}
    </ul>
  )
}
