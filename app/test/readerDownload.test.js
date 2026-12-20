import assert from 'node:assert/strict'
import test from 'node:test'
import { onRequest } from '../functions/reader-download.js'

const ticket = 'af'.repeat(32)
const uploaded = new Date('2026-12-18T08:11:00Z')
const body = '{"book":"test"}'

function fixture(t) {
  const fetch = t.mock.method(globalThis, 'fetch', async () => Response.json({ key: 'book.json' }))
  const get = t.mock.fn(async (_, { range }) => ({
    uploaded, size: body.length, body: new Response(range ? body[0] : body).body,
  }))
  const request = async (status, headers = {}, method = 'GET', env = { BOOKS: { get } }) => {
    const input = new Request('https://jp-ebook-reader.pages.dev/reader-download?key=other.json', {
      method, headers: { 'X-Reader-Ticket': ticket, ...headers },
    })
    const response = await onRequest({ request: input, env })
    assert.equal(response.status, status)
    assert.equal(response.headers.get('cache-control'), 'private, no-store')
    assert.equal(response.headers.get('cross-origin-resource-policy'), 'same-origin')
    assert.equal(response.headers.get('x-content-type-options'), 'nosniff')
    if (status >= 400) assert.equal(await response.text(), '')
    return response
  }
  return { fetch, get, request }
}

test('ticket syntax, method and range are checked before requesting permission or accessing storage', async t => {
  const { request, fetch, get } = fixture(t)
  for (const value of ['', 'x', ticket.slice(1), ticket + 'a', 'g'.repeat(64)]) {
    await request(401, { 'X-Reader-Ticket': value })
  }
  for (const range of ['bytes=0-1', 'bytes=0-', 'bytes=0-0,2-3']) await request(416, { Range: range })
  await request(405, {}, 'POST')
  await request(503, {}, 'GET', {})
  assert.equal(fetch.mock.callCount(), 0)
  assert.equal(get.mock.callCount(), 0)
})

test('failed, refused and invalid permission responses never read an object', async t => {
  const { request, fetch, get } = fixture(t)
  fetch.mock.mockImplementationOnce(async () => new Response('revoked', { status: 401 }))
  await request(401)
  fetch.mock.mockImplementationOnce(async () => new Response('error', { status: 502 }))
  await request(503)
  fetch.mock.mockImplementationOnce(async () => Response.redirect('https://other.example/', 307))
  await request(503)
  fetch.mock.mockImplementationOnce(async () => { throw new Error('unavailable') })
  await request(503)
  for (const key of [null, 'x.pdf', 'a/b.json', 'x\\y.json', '.hidden.json', 'backups/a.json',
    ' .json', 'a\nb.json', 'a\ud800.json', '本'.repeat(340) + '.json', 'jmdict-v2.json']) {
    fetch.mock.mockImplementationOnce(async () => Response.json({ key }))
    await request(403)
  }
  assert.equal(get.mock.callCount(), 0)
})

test('only the opaque ticket goes to the API, and only the approved key goes to R2', async t => {
  const { request, fetch, get } = fixture(t)
  const headers = { Authorization: 'Bearer ' + 'cc'.repeat(32), Cookie: 'session=private' }
  const check = await request(206, { ...headers, Range: 'bytes=0-0' })
  assert.equal(await check.text(), '{')
  assert.equal(check.headers.get('last-modified'), uploaded.toUTCString())
  assert.equal(check.headers.get('content-range'), 'bytes 0-0/' + body.length)
  const full = await request(200, headers)
  assert.equal(await full.text(), body)
  assert.equal(full.headers.get('content-range'), null)
  assert.equal(full.headers.get('content-type'), 'application/json')
  assert.equal(fetch.mock.callCount(), 2)
  for (const [i, call] of fetch.mock.calls.entries()) {
    const [url, options] = call.arguments
    assert.equal(url, 'https://api.sknitterinstance.com/reader/api/redeem')
    assert.equal(options.method, 'POST')
    assert.equal(options.redirect, 'manual')
    assert.deepEqual(Object.fromEntries(new Headers(options.headers)), { 'content-type': 'application/json' })
    assert.deepEqual(JSON.parse(options.body), { ticket, check: i === 0 })
  }
  assert.deepEqual(get.mock.calls.map(c => c.arguments), [
    ['book.json', { range: { offset: 0, length: 1 } }], ['book.json', {}],
  ])
})

test('dictionary access is supported and storage failures return empty, uncached responses', async t => {
  const { request, fetch, get } = fixture(t)
  fetch.mock.mockImplementation(async () => Response.json({ key: 'jmdict-v4.json' }))
  get.mock.mockImplementationOnce(async () => null)
  await request(404)
  assert.equal(get.mock.calls[0].arguments[0], 'jmdict-v4.json')
  get.mock.mockImplementationOnce(async () => { throw new Error('unavailable') })
  await request(503)
})
