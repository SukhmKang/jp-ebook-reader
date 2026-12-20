import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { useKuromoji } from '../hooks/useKuromoji'
import { useDict } from '../hooks/useDict'
import { useExplanation } from '../hooks/useExplanation'
import { useLookupTrial } from '../hooks/useLookupTrial'
import { explainPassageInJapanese } from '../utils/openai'
import { isExcluded, setExcluded } from '../utils/trial.js'
import PenButton from './PenButton'

function KnownWord({ wordKey }) {
  const [known, setKnown] = useState(null)
  const [saving, setSaving] = useState(false)
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    let cancelled = false
    isExcluded(wordKey).then(value => {
      if (!cancelled) setKnown(value)
    }).catch(() => {})
    return () => { cancelled = true }
  }, [wordKey])

  async function toggle() {
    setSaving(true)
    setFailed(false)
    try {
      await setExcluded(wordKey, !known)
      setKnown(!known)
    } catch {
      setFailed(true)
    } finally {
      setSaving(false)
    }
  }
  if (known == null) return null
  return (
    <PenButton onPress={toggle} disabled={saving} aria-pressed={known}
      title={known ? 'Undo exclusion from reading suggestions' : 'Exclude from reading suggestions'}
      className="shrink-0 px-1 text-xs text-[var(--paper-dim)] aria-pressed:text-[#e49979]">
      {failed ? 'Retry' : known ? '✓ 知ってる' : '知ってる'}
    </PenButton>
  )
}

function Entry({ entry, term, onExpand }) {
  const [expanded, setExpanded] = useState(false)
  const senses = entry.senses
  const meanings = senses?.length ? senses.map(s => s.glosses.join('; ')) : entry.meanings ?? []
  const readings = (entry.readings ?? [entry.reading]).filter(Boolean)
  const title = entry.headword ?? term
  return (
    <div className="border-b py-2.5" style={{ borderColor: 'var(--ink-line)' }}>
      <div className="flex flex-wrap items-baseline gap-x-2">
        <span className="text-lg font-display">{title}</span>
        <span className="text-sm text-[var(--paper-dim)]">{readings.filter(r => r !== title).join('、')}</span>
        <span className="text-xs text-[var(--paper-dim)]">{entry.pos?.join(', ')}</span>
        {entry.common && <span className="text-[11px] text-[#e49979]">common</span>}
      </div>
      <ol className="text-sm list-decimal pl-5 mt-1 space-y-1">
        {meanings.slice(0, expanded ? undefined : 3).map((meaning, i) => (
          <li key={i}>
            {meaning}
            {entry.contextualSenseId && senses?.[i]?.id === entry.contextualSenseId && (
              <span className="ml-2 text-xs text-[#f0b487]" title="文脈に合う意味" aria-label="文脈に合う意味">★</span>
            )}
          </li>
        ))}
      </ol>
      {meanings.length > 3 && (
        <button className="text-xs text-[var(--paper-dim)] py-1.5" onClick={() => {
          if (!expanded) onExpand()
          setExpanded(!expanded)
        }}>
          {expanded ? 'Show less' : `Show ${meanings.length - 3} more meanings`}
        </button>
      )}
    </div>
  )
}

function Definitions({ match, onExpand }) {
  const [showAll, setShowAll] = useState(false)
  const entries = match.groups.flatMap(({ term, entries }) => entries.map(entry => ({ term, entry })))
  return (
    <>
      {match.uncertain && (
        <p className="pt-2 text-xs text-[var(--paper-dim)]">No clear match in context. Compare the meanings below.</p>
      )}
      {match.name && (
        <p className="text-sm pt-2 text-[#f0b487]">
          {match.name.text} {match.name.reading} · {match.name.fromBook ? 'reading elsewhere in this book' : 'likely a name'}
        </p>
      )}
      {entries.slice(0, showAll ? undefined : 4).map(({ entry, term }, i) => (
        <Entry key={entry.id ?? `${term}-${i}`} entry={entry} term={term} onExpand={onExpand} />
      ))}
      {entries.length > 4 && (
        <button className="w-full py-2 text-sm text-[var(--paper-dim)]" onClick={() => {
          if (!showAll) onExpand()
          setShowAll(!showAll)
        }}>
          {showAll ? 'Fewer entries' : `Show ${entries.length - 4} more entries`}
        </button>
      )}
    </>
  )
}

function PassagePreview({ passage: { paraText, focus } }) {
  const [expanded, setExpanded] = useState(false)
  // The focus uses JS string offsets. Trim only the display, by whole
  // characters on each side, keeping this occurrence in view.
  const before = Array.from(paraText.slice(0, focus?.start ?? 0))
  const after = Array.from(paraText.slice(focus?.end ?? 0))
  const long = before.length + after.length > 44
  const compact = long && !expanded
  return (
    <div role="group" aria-label="説明する文" className="flex items-start gap-2 mb-2">
      <p lang="ja"
        className="flex-1 min-w-0 text-sm leading-relaxed whitespace-pre-wrap break-words text-[var(--paper-dim)]">
        {compact && before.length > 22 ? '…' + before.slice(-22).join('') : before.join('')}
        {focus && (
          <mark className="rounded-sm bg-[var(--vermillion-soft)] text-[#f0b487]">
            {paraText.slice(focus.start, focus.end)}
          </mark>
        )}
        {compact && after.length > 22 ? after.slice(0, 22).join('') + '…' : after.join('')}
      </p>
      {long && (
        <PenButton onPress={() => setExpanded(!expanded)} aria-expanded={expanded}
          className="shrink-0 px-2 text-xs text-[#e49979]">
          {expanded ? '折りたたむ' : '全文を見る'}
        </PenButton>
      )}
    </div>
  )
}

function Explain({ getExplanation, start, span, editing, onExplain }) {
  const [prompt, setPrompt] = useState('')
  const [showPrompt, setShowPrompt] = useState(false)
  const [online, setOnline] = useState(navigator.onLine)
  const passage = useMemo(() => online ? getExplanation(start, span) : null,
    [getExplanation, online, start, span])
  const send = useCallback((question, append, signal) =>
    explainPassageInJapanese(passage, append, question, signal), [passage])
  const { explain, explaining, explanation, error } = useExplanation(send)
  function requestExplanation() {
    if (!passage || editing || explaining) return
    onExplain()
    explain(showPrompt ? prompt : '')
  }
  useEffect(() => {
    const update = () => setOnline(navigator.onLine)
    window.addEventListener('offline', update)
    window.addEventListener('online', update)
    return () => {
      window.removeEventListener('offline', update)
      window.removeEventListener('online', update)
    }
  }, [])

  if (!online) return <p className="text-xs mt-3 text-[var(--paper-dim)]">Explanations require a connection.</p>
  if (!passage) return <p className="text-xs mt-3 text-[var(--paper-dim)]">No passage available for this lookup.</p>
  return (
    <div className="mt-3">
      <PassagePreview passage={passage} />
      {/* Keep the optional handwriting target away from ordinary Pencil taps. */}
      {showPrompt && (
        <input
          autoFocus
          type="text"
          aria-label="気になる点（任意）"
          placeholder="気になる点（任意）"
          value={prompt}
          disabled={editing}
          onChange={e => setPrompt(e.target.value)}
          onKeyDown={e => {
            if (e.key === 'Enter' && !e.nativeEvent.isComposing && !explaining) requestExplanation()
          }}
          className="w-full rounded-sm px-3 py-2 mb-4 bg-[var(--ink)]"
        />
      )}
      <div className="flex gap-2">
        <PenButton
          onPress={requestExplanation}
          disabled={editing || explaining}
          className="text-sm disabled:opacity-50 px-3 py-2 rounded-sm flex-1 font-display border text-[#e49979]"
        >
          {explaining ? 'やさしく説明中…' : 'やさしく説明'}
        </PenButton>
        <PenButton
          onPress={() => setShowPrompt(!showPrompt)}
          aria-expanded={showPrompt}
          disabled={editing}
          className="px-2 text-sm text-[var(--paper-dim)] disabled:opacity-50"
        >
          {showPrompt ? '質問を閉じる' : '質問を追加'}
        </PenButton>
      </div>
      {error && <p className="text-xs mt-2 text-[#e49979]">{error}</p>}
      {explanation && (
        <div className="text-sm mt-3 leading-relaxed prose prose-sm prose-invert prose-p:my-1 prose-li:my-0 max-w-none">
          <ReactMarkdown remarkPlugins={[remarkGfm]}>{explanation}</ReactMarkdown>
        </div>
      )}
    </div>
  )
}

export default function DictPopup({ tap, getExplanation, onClose }) {
  const { tokenizer, failed: tokenizerFailed, retry: retryTokenizer } = useKuromoji()
  const { lookup, ready, error, retry } = useDict()
  const [target, setTarget] = useState(tap)
  const [selection, setSelection] = useState(null)
  const [edit, setEdit] = useState(null)
  const overlayRef = useRef(null)
  const bodyRef = useRef(null)
  const scrollIntent = useRef(false)
  const results = useMemo(() => lookup(tokenizer, target), [lookup, tokenizer, target])
  const match = results.find(r => r.span === selection) ?? results[0]
  const trial = useLookupTrial(match, tap, target.manual, edit !== null)
  const at = target.hitOffset ?? target.charOffset
  const annotation = target.ruby?.find(r => r.start <= at && at < r.end)
  const span = match?.span ?? annotation?.base ?? target.text
  const start = match?.offset ?? annotation?.start ?? target.charOffset
  const printed = target.ruby?.filter(r => r.start < start + span.length && r.end > start)
  const text = target.paraText
  const left = Array.from(text.slice(0, start))
  const right = Array.from(text.slice(start))
  const before = left.slice(-5).join('')
  const after = Array.from(text.slice(start + span.length)).slice(0, 6).join('')

  useEffect(() => {
    scrollIntent.current = false
    bodyRef.current?.scrollTo(0, 0)
  }, [start, span])

  function select(next) {
    setTarget(next)
    setEdit(null)
    setSelection(null)
  }

  function move(offset) {
    const word = target.words?.find(w => w.charOffset === offset)?.word
    select({
      ...target, exact: true, hitOffset: offset, charOffset: offset,
      text: word?.text ?? Array.from(text.slice(offset))[0], senseRanking: word?.sense_ranking,
    })
  }

  // Pin the sheet to the visual viewport during iOS zoom and keyboard changes.
  useEffect(() => {
    const vv = window.visualViewport
    if (!vv) return
    function update() {
      if (!overlayRef.current) return
      Object.assign(overlayRef.current.style, {
        top: `${vv.offsetTop}px`, left: `${vv.offsetLeft}px`,
        width: `${vv.width}px`, height: `${vv.height}px`,
      })
    }
    update()
    vv.addEventListener('scroll', update)
    vv.addEventListener('resize', update)
    return () => {
      vv.removeEventListener('scroll', update)
      vv.removeEventListener('resize', update)
    }
  }, [])

  return (
    <div ref={overlayRef} className="fixed inset-0 z-50" onClick={onClose}>
      <div role="dialog" aria-label="Dictionary" className="absolute bottom-0 inset-x-0 flex flex-col max-h-[72%] rounded-t-2xl shadow-2xl border-t-2 border-[var(--vermillion)] bg-[var(--ink-soft)]"
        onClick={e => e.stopPropagation()}>
        <div className="shrink-0 px-3 py-1 border-b border-[var(--ink-line)]">
          <div className="flex gap-1 items-center">
            {edit === null ? (
              <>
                <button className="p-2 disabled:opacity-30" disabled={!left.length}
                  aria-label="Previous character" onClick={() => move(start - left.at(-1).length)}>‹</button>
                <button className="min-w-0 py-1 truncate text-sm text-[var(--paper-dim)]"
                  aria-label="Edit lookup" onClick={() => setEdit(span)}>
                  {before}<strong className="text-[var(--paper)] text-lg bg-[var(--vermillion-soft)] px-0.5">{span}</strong>{after}
                </button>
                <button className="p-2 disabled:opacity-30" disabled={right.length < 2}
                  aria-label="Next character" onClick={() => move(start + right[0].length)}>›</button>
                {trial.key && <KnownWord key={trial.key} wordKey={trial.key} />}
                <button className="ml-auto p-2 text-xs text-[#e49979]" onClick={() => setEdit(span)}>Edit</button>
                {target.manual && <button className="p-1 text-xs" onClick={() => select(tap)}>Reset</button>}
              </>
            ) : (
              <form className="flex flex-1 min-w-0 items-center gap-2" onSubmit={e => {
                e.preventDefault()
                const value = edit.trim()
                if (value) select({ text: value, paraText: value, charOffset: 0, exact: true, manual: true })
              }}>
                <input autoFocus aria-label="Lookup text" className="flex-1 min-w-0 rounded bg-[var(--ink)] p-2"
                  value={edit} onChange={e => setEdit(e.target.value)} onFocus={e => e.target.select()}
                  onKeyDown={e => { if (e.key === 'Escape') setEdit(null) }} />
                <button type="submit" className="text-sm text-[#e49979]">Look up</button>
                <button type="button" className="text-xs" onClick={() => setEdit(null)}>Cancel</button>
              </form>
            )}
            <button className="px-2 py-1 text-xl" aria-label="Close dictionary" onClick={onClose}>×</button>
          </div>
          {results.length > 1 && edit === null && (
            <div className="flex gap-1.5 overflow-x-auto pb-1">
              {results.map(result => (
                <button key={result.span} aria-pressed={result === match} onClick={() => setSelection(result.span)}
                  className="shrink-0 rounded px-2 py-1 text-sm bg-[var(--ink)] aria-pressed:bg-[var(--vermillion)] aria-pressed:text-white">
                  {result.span}
                </button>
              ))}
            </div>
          )}
        </div>
        <div ref={bodyRef} className="px-4 pb-4 overflow-y-auto overscroll-contain"
          onWheel={() => { scrollIntent.current = true }}
          onTouchMove={() => { scrollIntent.current = true }}
          onPointerMove={e => { if (e.buttons) scrollIntent.current = true }}
          onScroll={e => {
            if (scrollIntent.current && e.currentTarget.scrollTop >= 24) trial.mark('scroll')
          }}>
          {printed?.length > 0 && (
            <p className="pt-2 text-sm text-[var(--paper-dim)]">
              Furigana <span lang="ja" className="text-[var(--paper)]">
                {printed.map(r => `${r.base}（${r.text}）`).join('、')}
              </span>
            </p>
          )}
          {ready && tokenizerFailed && (
            <p className="mt-2 text-xs text-[var(--paper-dim)]">
              Basic lookup only. <button className="underline" onClick={retryTokenizer}>Retry Japanese analysis</button>
            </p>
          )}
          {error ? (
            <p className="mt-3 text-sm">{error} <button className="underline" onClick={retry}>Retry</button></p>
          ) : !ready ? (
            <p className="mt-3 text-sm">Loading dictionary…</p>
          ) : match ? (
            <Definitions key={`${start}:${span}`} match={match} onExpand={() => trial.mark('expanded')} />
          ) : (
            <p className="mt-3 text-sm">No match. Change the starting character or edit the scanned text.</p>
          )}
          {ready && !target.manual && (
            <Explain key={`explain:${start}:${span}`} getExplanation={getExplanation} start={start} span={span}
              editing={edit !== null} onExplain={() => trial.mark('explain')} />
          )}
        </div>
      </div>
    </div>
  )
}
