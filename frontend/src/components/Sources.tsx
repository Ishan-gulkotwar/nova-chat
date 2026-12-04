import type { Source } from '../lib/api.ts'

/** The documents an answer drew on. Each entry expands to show the excerpt the model saw. */
export function Sources({ sources }: { sources: Source[] }) {
  return (
    <div aria-label="Sources" className="space-y-1">
      <p className="text-xs font-medium text-zinc-500">Sources</p>
      <ol className="space-y-1">
        {sources.map((source) => (
          <li key={source.index}>
            <details className="group rounded-lg border border-zinc-800 bg-zinc-900/60 text-xs">
              <summary className="cursor-pointer list-none px-3 py-1.5 text-zinc-300 hover:text-white">
                <span className="mr-1.5 text-indigo-400">[{source.index}]</span>
                {source.filename}
                {source.page !== null && <span className="text-zinc-500"> · p. {source.page}</span>}
              </summary>
              <p className="border-t border-zinc-800 px-3 py-2 whitespace-pre-wrap text-zinc-400">
                {source.snippet}
                {source.snippet.length >= 300 && '…'}
              </p>
            </details>
          </li>
        ))}
      </ol>
    </div>
  )
}
