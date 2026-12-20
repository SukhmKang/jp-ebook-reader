import { API_BASE_URL } from './apiBase.js'
import { readerDevice } from './device.js'

const options = {
  cache: 'no-store', credentials: 'omit', redirect: 'error', referrerPolicy: 'no-referrer',
}

export async function readerPost(action, body, signal) {
  const token = await readerDevice.deviceToken()
  if (signal?.aborted) throw signal.reason
  const response = await fetch(API_BASE_URL + '/api/' + action, {
    ...options, method: 'POST', signal, body: JSON.stringify(body),
    headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + token },
  })
  if (response.status === 401) {
    await readerDevice.rejectDevice(token)
    const error = new Error('Pair this device in Library to use online features.')
    error.name = 'PairingRequiredError'
    throw error
  }
  return response
}

export async function readerAsset(request) {
  const response = await readerPost('assets', request, AbortSignal.timeout(20000))
  if (!response.ok) throw new Error('Could not authorize download. Please try again.')
  const { url, ticket } = await response.json()
  if (url !== 'https://jp-ebook-reader.pages.dev/reader-download' ||
      typeof ticket !== 'string' || !/^[a-f0-9]{64}$/.test(ticket)) {
    throw new Error('Invalid reader download.')
  }
  return (check = false) => fetch(url, {
    ...options,
    headers: { 'X-Reader-Ticket': ticket, ...(check && { Range: 'bytes=0-0' }) },
  })
}
