import { useEffect, useState } from 'react'
import { pairTrial, pauseTrial, readTrial, setExcluded, syncTrial, watchTrial } from '../utils/trial'

const button = 'rounded border border-[var(--ink-line)] px-3 py-2 text-xs text-[var(--paper)] disabled:opacity-50'
const count = (n, noun) => n + ' ' + noun + (n === 1 ? '' : 's')

function downloadReport(report) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(report, null, 2)], { type: 'application/json' }))
  const link = document.createElement('a')
  link.href = url
  link.download = 'reading-trial.json'
  link.click()
  setTimeout(() => URL.revokeObjectURL(url), 60000)
}

function Word({ word, onToggle }) {
  const event = word.attempts.find(e => e.at === word.qualifiedAt) ?? word.attempts.at(-1)
  const marked = word.reason === 'Marked known'
  return (
    <li className="flex items-center justify-between gap-3 py-2 border-t border-[var(--ink-line)]">
      <div className="min-w-0">
        <div className="flex flex-wrap items-baseline gap-x-2">
          <span lang="ja" className="text-base text-[var(--paper)]">{word.term}</span>
          <span lang="ja">{word.reading}</span>
          <span className={word.qualifiedAt ? 'text-[#e49979]' : ''}>{word.reason}</span>
        </div>
        <p className="break-words">{event.sense && '★ ' + event.sense + ' · '}{event.book} p. {event.page}</p>
        <p>{count(word.attempts.length, 'lookup')} · {(event.ms / 1000).toFixed(1)}s · {event.signal}
          {word.needed > 1 && ` · ${word.days}/${word.needed} days`}
        </p>
      </div>
      <button className={button + ' shrink-0'} onClick={() => onToggle(word.key, !marked)}>
        {marked ? 'Undo' : '知ってる'}
      </button>
    </li>
  )
}

export default function TrialPanel() {
  const [trial, setTrial] = useState(null)
  const [code, setCode] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [showAll, setShowAll] = useState(false)
  const report = trial?.report

  useEffect(() => {
    let serial = 0
    function refresh() {
      const request = ++serial
      readTrial().then(state => {
        if (request === serial) setTrial(state)
      }).catch(() => setError('Trial storage is unavailable. Check device storage.'))
    }
    const unwatch = watchTrial(refresh)
    refresh()
    return () => { serial++; unwatch() }
  }, [])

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

  function update(action) {
    setError('')
    action.catch(() => setError('Could not save. Check device storage.'))
  }

  const status = trial?.finished ? 'Complete' : trial?.paused ? 'Paused' : 'Logging'
  return (
    <details className="mb-5 text-xs text-[var(--paper-dim)]">
      <summary className="cursor-pointer py-2">
        <span className="font-display text-sm text-[var(--paper)]">Anki trial</span>
        {trial && <span> · {status} · {report.candidates} would add · {trial.pending ? trial.pending + ' pending sync' : 'Synced'}</span>}
      </summary>
      <div className="mt-1 max-w-2xl rounded border border-[var(--ink-line)] p-4 space-y-3 leading-relaxed">
        {!trial ? (
          <form onSubmit={pair} className="space-y-3">
            <p>Try automatic vocabulary selection for seven reading days. No cards will be created.</p>
            <p>Pair online once to load your Anki filters. Kanji lookups, lookup behavior, dictionary glosses and book locations are saved offline and synced privately to your server.</p>
            <div className="flex flex-wrap gap-2">
              <input className="min-w-0 rounded bg-[var(--ink-soft)] px-3 py-2 text-base" aria-label="Pairing code"
                placeholder="Pairing code" type="password" inputMode="numeric" autoComplete="one-time-code"
                value={code} onChange={e => setCode(e.target.value)} maxLength={24} />
              <button className={button} disabled={busy || !/^\d{12,16}$/.test(code.replace(/\s/g, ''))}>
                {busy ? 'Pairing…' : 'Start trial'}
              </button>
            </div>
          </form>
        ) : (
          <>
            <p className="text-sm text-[var(--paper)]">{trial.days.length}/7 reading days · {count(report.lookups, 'lookup')} · No cards created</p>
            <p>Using Anki reviews from {new Date(report.asOf).toLocaleDateString()}. Common words need deliberate lookups on more days. Tap <span className="whitespace-nowrap">知ってる</span> to exclude a word.</p>
            <div className="flex flex-wrap gap-2">
              {!trial.finished && <button className={button} onClick={() => update(pauseTrial(!trial.paused))}>
                {trial.paused ? 'Resume' : 'Pause'}
              </button>}
              <button className={button} onClick={() => downloadReport(report)}>Export log</button>
              {trial.pending > 0 && <button className={button} onClick={syncTrial}>Retry sync</button>}
            </div>
            <div className="flex gap-4">
              <button aria-pressed={!showAll} className="py-2 aria-pressed:text-[#e49979]" onClick={() => setShowAll(false)}>Would add ({report.candidates})</button>
              <button aria-pressed={showAll} className="py-2 aria-pressed:text-[#e49979]" onClick={() => setShowAll(true)}>All words ({report.words.length})</button>
            </div>
            {!showAll && !report.candidates && <p>No candidates yet. Check All words for skipped lookups.</p>}
            <ul className="max-h-72 overflow-y-auto">
              {report.words.filter(w => showAll || w.qualifiedAt).map(word => (
                <Word key={word.key} word={word} onToggle={(key, value) => update(setExcluded(key, value))} />
              ))}
            </ul>
          </>
        )}
        {error && <p role="alert" className="text-[#e49979]">{error}</p>}
      </div>
    </details>
  )
}
