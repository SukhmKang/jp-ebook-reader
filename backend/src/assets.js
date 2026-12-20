import { randomBytes } from 'node:crypto'

export function bookKey(request) {
  if (!request || typeof request !== 'object') return null
  if (request.kind === 'dictionary' && request.version === 4) return 'jmdict-v4.json'
  const name = request.filename
  // Only published top-level OCR exports. No path syntax, old dictionaries
  // or backup keys. R2 receives the literal key, never a URL to decode.
  if (request.kind !== 'ocr' || typeof name !== 'string' ||
      !/^[^./\\\p{Cc}\p{Cs}][^/\\\p{Cc}\p{Cs}]*$/u.test(name) ||
      !name.trim() || /^(?:jmdict(?:-v\d+)?|\.\.)$/i.test(name) ||
      Buffer.byteLength(name) > 1019) return null
  return name + '.json'
}

// The Pages Function streams R2 objects directly. Only the server knows
// which object each short-lived ticket can read. Restarting invalidates all
// tickets but never requires a paired device to enter another code.
export function createGrants(devices, now = Date.now) {
  const tickets = new Map()

  function issue(id, key) {
    const time = now()
    for (const [ticket, value] of tickets) {
      if (value.expires <= time) tickets.delete(ticket)
    }
    if (tickets.size >= 256) return null
    const ticket = randomBytes(32).toString('hex')
    tickets.set(ticket, { id, key, expires: time + 120000, checked: false })
    return { url: 'https://jp-ebook-reader.pages.dev/reader-download', ticket }
  }

  // One optional freshness check and one full transfer per grant.
  function redeem(ticket, check) {
    const grant = tickets.get(ticket)
    if (!grant || typeof check !== 'boolean' || grant.expires <= now() ||
        (check && grant.checked) || !devices.active(grant.id)) return null
    if (check) grant.checked = true
    else tickets.delete(ticket)
    return grant.key
  }
  return { issue, redeem }
}
