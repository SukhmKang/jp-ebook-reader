import { useEffect, useState } from 'react'
import { isPaired, pairDevice, unpairDevice, watchDevice } from '../utils/device'

const storageError = 'Could not save reader access. Check your browser storage and try again.'

export default function DevicePanel({ inputRef }) {
  const [paired, setPaired] = useState(null)
  const [online, setOnline] = useState(navigator.onLine)
  const [expanded, setExpanded] = useState(false)
  const [code, setCode] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    let serial = 0
    function refresh() {
      const request = ++serial
      isPaired().then(value => {
        if (request === serial) setPaired(value)
      }).catch(() => {
        if (request === serial) setError(storageError)
      })
    }
    const unwatch = watchDevice(value => {
      serial++
      setPaired(value)
      setExpanded(false)
      setError('')
      setCode('')
    })
    const connected = () => setOnline(navigator.onLine)
    refresh()
    window.addEventListener('online', connected)
    window.addEventListener('offline', connected)
    window.addEventListener('focus', refresh)
    return () => {
      serial++
      unwatch()
      window.removeEventListener('online', connected)
      window.removeEventListener('offline', connected)
      window.removeEventListener('focus', refresh)
    }
  }, [])

  async function submit(e) {
    e.preventDefault()
    if (busy || !online) return
    if (paired && !confirm('Revoke online reader access on this device? Saved books and Reading deck settings will stay here. You will need a new code to pair again.')) return
    setBusy(true)
    setError('')
    try {
      if (paired) await unpairDevice()
      else await pairDevice(code)
    } catch (err) {
      setError(err.name === 'Error' ? err.message : storageError)
    } finally {
      setBusy(false)
    }
  }

  return (
    <section aria-label="Reader access" className="mb-2 text-xs leading-relaxed text-[var(--paper-dim)]">
      {paired ? (
        <>
          <button className="flex items-center gap-2 py-2 text-sm text-[var(--paper)]"
            aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
            <span aria-hidden="true" className="text-[#e49979]">✓</span>
            Device paired
            <span aria-hidden="true" className="text-[var(--paper-dim)]">{expanded ? '▴' : '▾'}</span>
          </button>
          {expanded && (
            <div className="flex max-w-2xl flex-wrap items-center gap-x-4 gap-y-2 py-2">
              <p>Revoking access keeps saved books. The Reading deck has separate pairing and pause controls.</p>
              <button className="py-2 text-[#e49979] underline disabled:opacity-50"
                onClick={submit} disabled={busy || !online}>
                {busy ? 'Revoking…' : 'Revoke this device'}
              </button>
            </div>
          )}
        </>
      ) : paired === false && (
        <form onSubmit={submit} className="mb-4 flex flex-wrap items-center justify-between gap-3 rounded border border-[var(--ink-line)] bg-[var(--ink-soft)] p-4">
          <div className="min-w-0 flex-1 basis-64">
            <h2 className="mb-1 font-display text-base text-[var(--paper)]">Pair this device</h2>
            <p>Enter a one-time reader code to add books, download updates and use やさしく説明.</p>
            <p>Saved books stay available offline.</p>
          </div>
          <div className="flex w-full flex-wrap gap-2 sm:w-auto">
            <input ref={inputRef} aria-label="Reader code" placeholder="12-digit reader code" type="password"
              inputMode="numeric" autoComplete="one-time-code" maxLength={24}
              className="min-w-0 flex-1 basis-44 rounded border border-[var(--ink-line)] bg-[var(--ink)] px-3 py-2 text-base text-[var(--paper)]"
              value={code} disabled={busy} onChange={e => setCode(e.target.value)} />
            <button type="submit" disabled={busy || !online || !/^\d{12}$/.test(code.replace(/[\s-]/g, ''))}
              className="rounded border border-[var(--vermillion)] px-4 py-2 text-sm text-[#e49979] disabled:opacity-50">
              {busy ? 'Pairing…' : 'Pair device'}
            </button>
          </div>
        </form>
      )}
      {!online && <p role="status">Offline · Read saved books as usual.</p>}
      {error && <p role="alert" className="text-[#e49979]">{error}</p>}
    </section>
  )
}
