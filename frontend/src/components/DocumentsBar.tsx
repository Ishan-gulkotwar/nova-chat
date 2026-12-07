import type { DocumentInfo } from '../lib/api.ts'

interface DocumentsBarProps {
  documents: DocumentInfo[]
  onRemove: (document: DocumentInfo) => void
}

function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`
}

/** Chips for the files attached to this chat, with their processing status. */
export function DocumentsBar({ documents, onRemove }: DocumentsBarProps) {
  if (documents.length === 0) return null
  return (
    <ul
      aria-label="Documents in this chat"
      className="mx-auto flex w-full max-w-3xl flex-wrap gap-2 px-4 pb-2"
    >
      {documents.map((doc) => (
        <li
          key={doc.id}
          aria-label={doc.filename}
          title={doc.error ?? `${formatSize(doc.size_bytes)} · ${doc.chunk_count} passages indexed`}
          className={`flex max-w-xs items-center gap-2 rounded-lg border px-2.5 py-1 text-xs ${
            doc.status === 'error'
              ? 'border-red-900 bg-red-950/40 text-red-300'
              : 'border-zinc-700 bg-zinc-900'
          }`}
        >
          <span aria-hidden="true">📄</span>
          <span className="truncate">{doc.filename}</span>
          <span className="shrink-0 text-zinc-500" role="status">
            {doc.status === 'processing' && 'Indexing…'}
            {doc.status === 'ready' && '✓'}
            {doc.status === 'error' && 'Failed'}
          </span>
          <button
            type="button"
            onClick={() => onRemove(doc)}
            aria-label={`Remove ${doc.filename}`}
            className="shrink-0 text-zinc-500 hover:text-white"
          >
            ✕
          </button>
        </li>
      ))}
    </ul>
  )
}
