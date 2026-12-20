// The long-lived device credential never reaches this endpoint. Keep both
// the ticket and the book filename out of download URLs and caches.
const privateHeaders = {
  'Cache-Control': 'private, no-store',
  'X-Content-Type-Options': 'nosniff',
  'Cross-Origin-Resource-Policy': 'same-origin',
}
const empty = status => new Response(null, { status, headers: privateHeaders })

export async function onRequest({ request, env }) {
  if (request.method !== 'GET') return empty(405)
  const ticket = request.headers.get('X-Reader-Ticket')
  if (!ticket || !/^[a-f0-9]{64}$/.test(ticket)) return empty(401)
  if (!env.BOOKS) return empty(503)
  const range = request.headers.get('Range')
  if (range !== null && range !== 'bytes=0-0') return empty(416)
  const check = range !== null
  try {
    const permission = await fetch('https://api.sknitterinstance.com/reader/api/redeem', {
      // Workers on this compatibility date support manual redirects.
      // Reject every non-2xx below without forwarding a ticket anywhere.
      method: 'POST', redirect: 'manual',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ticket, check }),
      signal: AbortSignal.timeout(10000),
    })
    if (permission.status === 401) return empty(401)
    if (!permission.ok) return empty(503)
    const { key } = await permission.json()
    if (typeof key !== 'string' || !/^[^./\\\p{Cc}\p{Cs}][^/\\\p{Cc}\p{Cs}]*\.json$/u.test(key) ||
        !key.slice(0, -5).trim() || new TextEncoder().encode(key).length > 1024 ||
        (key !== 'jmdict-v4.json' && /^jmdict(?:-v\d+)?\.json$/i.test(key))) return empty(403)

    const object = await env.BOOKS.get(key, check ? { range: { offset: 0, length: 1 } } : {})
    if (!object) return empty(404)
    const headers = new Headers(privateHeaders)
    headers.set('Content-Type', 'application/json')
    headers.set('Last-Modified', object.uploaded.toUTCString())
    if (check) headers.set('Content-Range', 'bytes 0-0/' + object.size)
    return new Response(object.body, { status: check ? 206 : 200, headers })
  } catch {
    return empty(503)
  }
}
