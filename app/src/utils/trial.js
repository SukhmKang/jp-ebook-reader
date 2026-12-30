import { openDB } from 'idb'
import { lookupLog } from './lookupLog.js'

const URL = (import.meta.env?.VITE_READER_API_URL ||
  (import.meta.env?.DEV ? 'http://localhost:18130/reader' : 'https://api.sknitterinstance.com/reader')
).replace(/\/+$/, '') + '/api/trial'

// Keep the original name, version, token and row revisions so paired readers
// can continue past the old seven-day limit, even on their first offline launch.
let opening
function database() {
  opening ??= openDB('reader-trial', 1, {
    upgrade(db) {
      db.createObjectStore('config')
      const rows = db.createObjectStore('rows', { keyPath: 'id' })
      rows.createIndex('dirty', 'dirty')
    },
    terminated() { opening = null },
  }).catch(error => { opening = null; throw error })
  return opening
}

const progress = new EventTarget()
function changed() { progress.dispatchEvent(new Event('change')) }
export function watchTrial(fn, type = 'change') {
  progress.addEventListener(type, fn)
  return () => progress.removeEventListener(type, fn)
}

async function post(token, body) {
  const controller = new AbortController()
  const timeout = setTimeout(() => controller.abort(), 15000)
  try {
    const response = await fetch(URL, {
      method: 'POST', body: JSON.stringify(body), signal: controller.signal,
      headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + token },
      credentials: 'omit', redirect: 'error', cache: 'no-store', referrerPolicy: 'no-referrer',
    })
    if (response.status === 403) throw new Error('Check the code. It pairs one device only.')
    if (response.status === 429) throw new Error('Try again in a minute.')
    if (!response.ok) throw new Error('The lookup server is unavailable.')
    return await response.json()
  } finally {
    clearTimeout(timeout)
  }
}

export async function pairTrial(code) {
  const db = await database()
  // Commit the device token first so a dropped pairing response is recoverable.
  const tx = db.transaction('config', 'readwrite')
  const token = await tx.store.get('token') ?? crypto.randomUUID()
  await tx.store.put(token, 'token')
  await tx.done
  const { profile, ranks, startedAt } = await post(token, { action: 'pair', code: code.replace(/\s/g, '') })
  if (!Array.isArray(profile?.kanji) || !Array.isArray(profile.known) || !ranks || !startedAt) {
    throw new Error('Could not load the Reading deck settings.')
  }
  const setup = db.transaction('config', 'readwrite')
  await setup.store.put({ profile, ranks }, 'baseline')
  if (!await setup.store.get('trial')) {
    await setup.store.put({ startedAt, days: [], paused: false }, 'trial')
  }
  await setup.done
  changed()
}

export async function isExcluded(key) {
  const db = await database()
  const trial = await db.get('config', 'trial')
  if (!trial || trial.paused) return null
  return (await db.get('rows', 'exclude:' + key))?.value === true
}

export async function pauseTrial(paused) {
  const db = await database()
  const tx = db.transaction('config', 'readwrite')
  const trial = await tx.store.get('trial')
  if (trial) await tx.store.put({ ...trial, paused }, 'trial')
  await tx.done
  changed()
}

async function writeRow(id, value) {
  const db = await database()
  const tx = db.transaction(['config', 'rows'], 'readwrite')
  const config = tx.objectStore('config')
  const rows = tx.objectStore('rows')
  const trial = await config.get('trial')
  if (!trial || (trial.paused && value?.day)) return false
  const previous = await rows.get(id)
  if (value === null && !previous) return false
  await rows.put({ id, value, rev: (previous?.rev ?? 0) + 1, dirty: 1 })
  await tx.done
  changed()
  progress.dispatchEvent(new Event('rows'))
  syncTrial()
  return true
}

export const recordLookup = event => writeRow(event.id, event)
export const withdrawLookup = id => writeRow(id, null)
export const setExcluded = (key, value) => writeRow('exclude:' + key, value)

async function drain() {
  const db = await database()
  if (!await db.get('config', 'trial')) return
  const token = await db.get('config', 'token')
  while (navigator.onLine) {
    const batch = await db.getAllFromIndex('rows', 'dirty', 1, 50)
    if (!batch.length) return
    const rows = batch.map(({ id, rev, value }) => ({ id, rev, value }))
    const result = await post(token, { action: 'sync', rows })
    if (result.ok !== true) throw new Error('Lookup sync unconfirmed')
    const tx = db.transaction('rows', 'readwrite')
    for (const row of batch) {
      // A selection, visibility checkpoint or veto may change during the request.
      const current = await tx.store.get(row.id)
      if (current?.rev === row.rev) await tx.store.put({ ...current, dirty: 0 })
    }
    await tx.done
    changed()
  }
}

let running
let again = false
export function syncTrial() {
  if (!navigator.onLine || document.hidden) return
  if (running) { again = true; return }
  running = drain().catch(() => {
    // Pending rows are durable. Retry on the next foreground, connection or tick.
    again = false
    changed()
  }).finally(() => {
    running = null
    if (again) { again = false; syncTrial() }
  })
}

export function startTrialSync() {
  syncTrial()
  window.addEventListener('online', syncTrial)
  document.addEventListener('visibilitychange', syncTrial)
  const timer = setInterval(syncTrial, 60000)
  return () => {
    clearInterval(timer)
    window.removeEventListener('online', syncTrial)
    document.removeEventListener('visibilitychange', syncTrial)
  }
}

export async function readTrial() {
  const db = await database()
  const trial = await db.get('config', 'trial')
  if (!trial) return null
  return {
    paused: trial.paused,
    pending: await db.countFromIndex('rows', 'dirty', 1),
  }
}

// Only read history on demand. The library and sync acknowledgements should
// never replay years of lookups with an obsolete Anki profile.
export async function readLookupLog() {
  const db = await database()
  return lookupLog(await db.getAll('rows'))
}
