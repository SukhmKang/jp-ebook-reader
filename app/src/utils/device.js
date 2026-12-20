import { openDB } from 'idb'
import { API_BASE_URL } from './apiBase.js'

// Reader access must not migrate, block or clear the library or Anki databases.
let opening
function database() {
  opening ??= openDB('reader-device', 1, {
    upgrade(db) { db.createObjectStore('config') },
    terminated() { opening = null },
  }).catch(error => { opening = null; throw error })
  return opening
}

const storage = {
  async read() {
    const db = await database()
    return db.get('config', 'credential')
  },
  // Compare and change under one exclusive transaction across browser tabs.
  async update(change) {
    const db = await database()
    const tx = db.transaction('config', 'readwrite')
    const current = await tx.store.get('credential')
    const next = change(current)
    const operation = current !== next && (next
      ? tx.store.put(next, 'credential')
      : tx.store.delete('credential'))
    await Promise.all([operation, tx.done])
    return next
  },
}

function newToken() {
  return Array.from(crypto.getRandomValues(new Uint8Array(32)), n => n.toString(16).padStart(2, '0')).join('')
}

async function post(action, token, body) {
  const controller = new AbortController()
  const timeout = setTimeout(() => controller.abort(), 15000)
  try {
    const response = await fetch(API_BASE_URL + '/api/' + action, {
      method: 'POST', signal: controller.signal, body: JSON.stringify(body),
      headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + token },
      credentials: 'omit', redirect: 'error', cache: 'no-store', referrerPolicy: 'no-referrer',
    })
    if (response.status === 401 || response.status === 429) return response.status
    if (response.ok && (await response.json())?.ok === true) return 200
    return 503
  } catch {
    // An interrupted response may have reached the server. Keep the credential.
    return 503
  } finally {
    clearTimeout(timeout)
  }
}

export function createDeviceClient(store) {
  const listeners = new Set()
  const notify = paired => listeners.forEach(fn => fn(paired))

  async function deviceToken() {
    const current = await store.read()
    if (!current?.paired) {
      const error = new Error('Pair this device in Library to use online features.')
      error.name = 'PairingRequiredError'
      throw error
    }
    return current.token
  }

  async function rejectDevice(token) {
    // A late 401 from a previous session cannot remove a newer pairing.
    const current = await store.update(row => row?.paired && row.token === token ? undefined : row)
    if (!current?.paired) notify(false)
  }

  async function pairDevice(input) {
    const code = input.replace(/[\s-]/g, '')
    if (!/^\d{12}$/.test(code)) throw new Error('Enter your 12-digit reader code.')
    // Save before sending. A retry after an interrupted response must present
    // exactly the same token. Never persist the code itself.
    const current = await store.update(row => row ?? { token: newToken(), paired: false })
    if (current.paired) return notify(true)
    const { token } = current
    const status = await post('pair', token, { code })
    if (status === 401) {
      await store.update(row => row?.token === token && !row.paired ? undefined : row)
      throw new Error('Check your code. It may have expired or been used on another device.')
    }
    if (status === 429) throw new Error('Too many attempts. Wait a few minutes before trying again.')
    if (status !== 200) throw new Error('Could not confirm pairing. Try again with the same code.')
    const saved = await store.update(row => row?.token === token ? { token, paired: true } : row)
    if (!saved?.paired) throw new Error('Pairing changed in another window. Try again.')
    notify(true)
  }

  async function unpairDevice() {
    const token = await deviceToken()
    const status = await post('unpair', token, {})
    if (status !== 200 && status !== 401) {
      throw new Error('Could not confirm revocation. Try again when connected.')
    }
    await rejectDevice(token)
  }

  function watchDevice(fn) {
    listeners.add(fn)
    return () => listeners.delete(fn)
  }

  async function isPaired() { return (await store.read())?.paired === true }

  return { deviceToken, rejectDevice, pairDevice, unpairDevice, watchDevice, isPaired }
}

export const readerDevice = createDeviceClient(storage)
export const { pairDevice, unpairDevice, watchDevice, isPaired } = readerDevice
