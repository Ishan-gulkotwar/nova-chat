import type { Source } from '../lib/api.ts'

function domainOf(url: string): string {
  try {
    return new URL(url).hostname.replace(/^www\./, '')
  } catch {
    return url
  }
}

/** What an answer drew on: document excerpts and web pages. Each entry expands to show the excerpt. */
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
                {source.url ? (
                  <>
                    <span aria-hidden="true">🌐 </span>
                    {source.title || domainOf(source.url)}
                    <span className="text-zinc-500"> · {domainOf(source.url)}</span>
                  </>
                ) : (
                  <>
                    {source.filename}
                    {source.page != null && <span className="text-zinc-500"> · p. {source.page}</span>}
                  </>
                )}
              </summary>
              <div className="space-y-1 border-t border-zinc-800 px-3 py-2 text-zinc-400">
                <p className="whitespace-pre-wrap">
                  {source.snippet}
                  {source.snippet.length >= 300 && '…'}
                </p>
                {source.url && (
                  <a
                    href={source.url}
                    target="_blank"
                    rel="noreferrer noopener"
                    className="inline-block text-indigo-400 hover:underline"
                  >
                    Open {domainOf(source.url)} ↗
                  </a>
                )}
              </div>
            </details>
          </li>
        ))}
      </ol>
    </div>
  )
}
