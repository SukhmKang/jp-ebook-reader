import { useEffect, useMemo, useRef, useState } from 'react'

export default function SearchPanel({ pages, onJumpTo, onClose }) {
  const [query, setQuery] = useState('')
  const inputRef = useRef(null)
  const term = query.trim()
  const results = useMemo(() => {
    if (!term || !pages) return []
    const matches = []
    for (const [pageIndex, page] of pages.entries()) {
      // Vision inserts layout whitespace in full_text, including mid-word.
      const text = page?.full_text?.replace(/\s+/g, '') ?? ''
      const needle = term.replace(/\s+/g, '')
      const idx = text.indexOf(needle)
      if (idx === -1) continue
      const start = Math.max(0, idx - 20)
      const snippet = text.slice(start, idx + needle.length + 40)
      matches.push({ pageIndex, snippet, matchStart: idx - start, length: needle.length })
    }
    return matches
  }, [term, pages])
  const searching = !pages

  useEffect(() => { inputRef.current?.focus() }, [])

  return (
    <div className="fixed inset-0 z-50 flex flex-col" style={{ background: 'rgba(21,18,15,0.92)' }} onClick={onClose}>
      <div
        className="border-b p-4 flex gap-3 items-center"
        style={{ background: 'var(--ink-soft)', borderColor: 'var(--ink-line)' }}
        onClick={(e) => e.stopPropagation()}
      >
        <input
          ref={inputRef}
          type="text"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="Search in book..."
          onKeyDown={e => { if (e.key === 'Escape') onClose() }}
          className="flex-1 rounded-sm px-4 py-2 text-sm outline-none focus:ring-1 placeholder:opacity-60"
          style={{ background: 'var(--ink)', color: 'var(--paper)', borderColor: 'var(--vermillion)' }}
        />
        <button className="text-xl transition-colors" style={{ color: 'var(--paper-faint)' }} onClick={onClose}>×</button>
      </div>

      <div
        className="flex-1 overflow-y-auto"
        onClick={(e) => e.stopPropagation()}
      >
        {searching && <p className="text-sm p-4" style={{ color: 'var(--paper-faint)' }}>Searching...</p>}
        {!searching && term && results.length === 0 && (
          <p className="text-sm p-4" style={{ color: 'var(--paper-faint)' }}>No results found.</p>
        )}
        {results.map((r, i) => (
          <button
            key={i}
            className="w-full text-left px-4 py-3 border-b transition-colors hover:bg-white/5"
            style={{ borderColor: 'var(--ink-line)' }}
            onClick={() => { onJumpTo(r.pageIndex); onClose() }}
          >
            <span className="text-xs font-display block mb-1" style={{ color: 'var(--vermillion)' }}>Page {r.pageIndex + 1}</span>
            <span className="text-sm leading-relaxed" style={{ color: 'var(--paper-dim)' }}>
              {r.snippet.slice(0, r.matchStart)}
              <mark className="rounded px-0.5" style={{ background: 'var(--vermillion)', color: 'var(--paper)' }}>
                {r.snippet.slice(r.matchStart, r.matchStart + r.length)}
              </mark>
              {r.snippet.slice(r.matchStart + r.length)}
            </span>
          </button>
        ))}
      </div>
    </div>
  )
}
