import { openDB } from 'idb'
import { trialReport } from './trialReport.js'

const URL = (import.meta.env?.VITE_READER_API_URL ||
  (import.meta.env?.DEV ? 'http://localhost:18130/reader' : 'https://api.sknitterinstance.com/reader')
).replace(/\/+$/, '') + '/api/trial'

// Separate storage keeps book imports and pre-existing offline databases untouched.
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
export function watchTrial(fn) {
  progress.addEventListener('change', fn)
  return () => progress.removeEventListener('change', fn)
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
    if (!response.ok) throw new Error('The trial server is unavailable.')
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
    throw new Error('Could not load the trial settings.')
  }
  const setup = db.transaction('config', 'readwrite')
  await setup.store.put({ profile, ranks }, 'baseline')
  if (!await setup.store.get('trial')) {
    await setup.store.put({ startedAt, days: [], paused: false }, 'trial')
  }
  await setup.done
  changed()
}

function today() {
  const now = new Date()
  const pad = n => String(n).padStart(2, '0')
  return [now.getFullYear(), pad(now.getMonth() + 1), pad(now.getDate())].join('-')
}

function finished(trial, day = today()) {
  return trial.days.length >= 7 && !trial.days.includes(day)
}

export async function isExcluded(key) {
  const db = await database()
  const trial = await db.get('config', 'trial')
  if (!trial || trial.paused || finished(trial)) return null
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
  if (!trial) return false
  const previous = await rows.get(id)
  if (value === null && !previous) return false
  // When an interrupted lookup is corrected to kana (or moved to a new
  // date), its checkpoint might be the only observation on that day.
  const priorDay = previous?.value?.day
  if (priorDay && priorDay !== value?.day) {
    const others = await rows.getAll()
    if (!others.some(row => row.id !== id && row.value?.day === priorDay)) {
      trial.days = trial.days.filter(day => day !== priorDay)
    }
  }
  if (value?.day) {
    if (trial.paused || finished(trial, value.day)) return false
    if (!trial.days.includes(value.day)) trial.days.push(value.day)
  }
  if (priorDay !== value?.day) await config.put(trial, 'trial')
  await rows.put({ id, value, rev: (previous?.rev ?? 0) + 1, dirty: 1 })
  await tx.done
  changed()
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
    if (result.ok !== true) throw new Error('Trial sync unconfirmed')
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
  const baseline = await db.get('config', 'baseline')
  const rows = await db.getAll('rows')
  return {
    ...trial, finished: finished(trial),
    pending: rows.filter(row => row.dirty).length,
    report: trialReport({ ...baseline, rows }),
  }
}
