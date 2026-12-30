import { useEffect, useState } from 'react'
import { pairTrial, pauseTrial, readLookupLog, readTrial, setExcluded, syncTrial, watchTrial } from '../utils/trial'

const button = 'rounded border border-[var(--ink-line)] px-3 py-2 text-xs text-[var(--paper)] disabled:opacity-50'
const count = (n, noun) => n + ' ' + noun + (n === 1 ? '' : 's')
const pageSize = 40

function downloadReport(report) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(report, null, 2)], { type: 'application/json' }))
  const link = document.createElement('a')
  link.href = url
  link.download = 'reading-lookups.json'
  link.click()
  setTimeout(() => URL.revokeObjectURL(url), 60000)
}

function Word({ word, onToggle }) {
  const event = word.attempts.at(-1)
  return (
    <li className="flex items-center justify-between gap-3 py-2 border-t border-[var(--ink-line)]">
      <div className="min-w-0">
        <div className="flex flex-wrap items-baseline gap-x-2">
          <span lang="ja" className="text-base text-[var(--paper)]">{word.term}</span>
          <span lang="ja">{word.reading}</span>
          {word.excluded && <span>Marked known</span>}
        </div>
        {event && <p className="break-words">{count(word.attempts.length, 'lookup')} · {event.sense && '★ ' + event.sense + ' · '}{event.book} p. {event.page}</p>}
      </div>
      <button className={button + ' shrink-0'} onClick={() => onToggle(word.key, !word.excluded)}>
        {word.excluded ? 'Undo' : '知ってる'}
      </button>
    </li>
  )
}

function useLookupData(load, event) {
  const [data, setData] = useState(null)
  const [error, setError] = useState('')

  useEffect(() => {
    let serial = 0
    function refresh() {
      const request = ++serial
      load().then(value => {
        if (request === serial) setData(value)
      }).catch(() => {
        if (request === serial) setError('Lookup storage is unavailable. Check device storage.')
      })
    }
    const unwatch = watchTrial(refresh, event)
    refresh()
    return () => { serial++; unwatch() }
  }, [load, event])

  return [data, error, setError]
}

function LookupHistory() {
  const [log, error, setError] = useLookupData(readLookupLog, 'rows')
  const [onlyKnown, setOnlyKnown] = useState(false)
  const [limit, setLimit] = useState(pageSize)

  function toggle(key, excluded) {
    setError('')
    setExcluded(key, excluded).catch(() => setError('Could not save. Check device storage.'))
  }

  const words = onlyKnown ? log?.words.filter(word => word.excluded) : log?.words
  return (
    <>
      {log && <>
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
          <span>This device · {count(log.readingDays, 'reading day')} · {count(log.lookups, 'lookup')}</span>
          <button className={button} onClick={() => downloadReport(log)}>Export log</button>
        </div>
        <label className="flex items-center gap-2 py-1">
          <input type="checkbox" checked={onlyKnown} onChange={e => {
            setOnlyKnown(e.target.checked)
            setLimit(pageSize)
          }} />
          Only marked known
        </label>
        {!words.length && <p>{onlyKnown ? 'No words marked known.' : 'No lookups yet.'}</p>}
        <ul className="max-h-72 overflow-y-auto">
          {words.slice(0, limit).map(word => <Word key={word.key} word={word} onToggle={toggle} />)}
        </ul>
        {words.length > limit && <button className={button} onClick={() => setLimit(n => n + pageSize)}>Show older words</button>}
      </>}
      {error && <p role="alert" className="text-[#e49979]">{error}</p>}
    </>
  )
}

export default function TrialPanel() {
  const [trial, error, setError] = useLookupData(readTrial, 'change')
  const [open, setOpen] = useState(false)
  const [code, setCode] = useState('')
  const [busy, setBusy] = useState(false)

  async function pair(e) {
    e.preventDefault()
    setBusy(true)
    setError('')
    try {
      await pairTrial(code)
      setCode('')
    } catch (e) {
      setError(e.name === 'Error' ? e.message : 'Connect to the internet to pair this device.')
    } finally { setBusy(false) }
  }

  function togglePause() {
    setError('')
    pauseTrial(!trial.paused).catch(() => setError('Could not save. Check device storage.'))
  }

  return (
    <details className="mb-5 text-xs text-[var(--paper-dim)]" onToggle={e => setOpen(e.currentTarget.open)}>
      <summary className="cursor-pointer py-2">
        <span className="font-display text-sm text-[var(--paper)]">Anki · Reading deck</span>
        {trial && <span> · {trial.paused ? 'Paused' : 'Logging'} · {trial.pending ? trial.pending + ' pending sync' : 'Lookups synced'}</span>}
      </summary>
      <div className="mt-1 max-w-2xl rounded border border-[var(--ink-line)] p-4 space-y-3 leading-relaxed">
        <p>When enabled, kanji lookups are saved offline and synced to your private server. Your Mac checks every five minutes while Anki is open between reviews. Jev uses short book excerpts via OpenRouter to select words for the Reading deck.</p>
        {!trial ? (
          <form onSubmit={pair} className="space-y-3">
            <p>Pair online once to enable automatic cards. The log includes lookup behavior, dictionary glosses and book locations.</p>
            <div className="flex flex-wrap gap-2">
              <input className="min-w-0 rounded bg-[var(--ink-soft)] px-3 py-2 text-base" aria-label="Pairing code"
                placeholder="Pairing code" type="password" inputMode="numeric" autoComplete="one-time-code"
                value={code} onChange={e => setCode(e.target.value)} maxLength={24} />
              <button className={button} disabled={busy || !/^\d{12,16}$/.test(code.replace(/\s/g, ''))}>
                {busy ? 'Pairing…' : 'Enable Reading deck'}
              </button>
            </div>
          </form>
        ) : (
          <>
            <p>Pause stops new lookups on this device. Mark a word <span lang="ja" className="whitespace-nowrap">知ってる</span> to exclude it from future cards. Existing cards stay in Anki.</p>
            <div className="flex flex-wrap gap-2">
              <button className={button} onClick={togglePause}>{trial.paused ? 'Resume' : 'Pause'}</button>
              {trial.pending > 0 && <button className={button} onClick={syncTrial}>Retry sync</button>}
            </div>
            {open && <LookupHistory />}
          </>
        )}
        {error && <p role="alert" className="text-[#e49979]">{error}</p>}
      </div>
    </details>
  )
}
