import assert from 'node:assert/strict'
import test from 'node:test'
import { openDeviceStore } from '../src/devices.js'

process.env.NODE_ENV = 'test'
process.env.EXPLAIN_PROVIDER = 'openrouter'
process.env.OPENROUTER_API_KEY = 'mock'
const Origin = 'https://jp-ebook-reader.pages.dev'
process.env.ALLOWED_ORIGINS = Origin
const { createServer } = await import('../src/server.js')

test('the same paired device controls assets and paid calls, including revocation', async t => {
  const devices = openDeviceStore(':memory:')
  const server = createServer(devices)
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
  t.after(() => new Promise(resolve => server.close(resolve)))
  const local = 'http://127.0.0.1:' + server.address().port + '/api/'
  const send = globalThis.fetch
  const calls = t.mock.method(globalThis, 'fetch', async (_, options) => {
    assert.equal(options.headers.Authorization, 'Bearer mock')
    return new Response('data: {"choices":[{"delta":{"content":"説明"},"finish_reason":"stop"}]}\n\n')
  })
  const credential = 'a'.repeat(64)
  async function post(route, body, status, token = credential) {
    const headers = { 'Content-Type': 'application/json' }
    if (route !== 'redeem') headers.Origin = Origin
    if (token) headers.Authorization = 'Bearer ' + token
    const res = await send(local + route, { method: 'POST', body: JSON.stringify(body), headers })
    assert.equal(res.status, status)
    assert.match(res.headers.get('Cache-Control'), /no-store/)
    return res
  }

  for (const route of ['assets','pair','explain','unpair']) {
    const res = await send(local + route, { method: 'OPTIONS', headers: { Origin } })
    assert.equal(res.status, 204)
    assert.match(res.headers.get('Access-Control-Allow-Headers'), /Authorization/)
    await post(route, {}, 401, null)
  }
  const passage = { paraText: '明日は晴れ。' }
  const book = { kind: 'ocr', filename: 'sample' }
  await post('explain', passage, 401)
  await post('explain', { imageData: 'data:image/jpeg;base64,YWJj' }, 401)
  await post('assets', book, 401)
  assert.equal(calls.mock.callCount(), 0)
  const { code } = devices.issue()
  await post('pair', { code }, 200)
  await post('pair', { code }, 200)
  await post('pair', { code }, 401, 'b'.repeat(64))
  await post('explain', passage, 200)
  assert.equal(calls.mock.callCount(), 1)
  await post('assets', { ...book, filename: 'backups/book' }, 400)
  const { ticket } = await (await post('assets', book, 200)).json()
  await post('redeem', { ticket: credential, check: false }, 401, null)
  const redemption = { ticket, check: true }
  assert.deepEqual(await (await post('redeem', redemption, 200, null)).json(), { key: 'sample.json' })
  await post('redeem', redemption, 401, null)
  await post('unpair', {}, 200)
  await post('redeem', { ticket, check: false }, 401, null)
  await post('explain', passage, 401)
  await post('assets', book, 401)
  await post('pair', { code }, 401)
  assert.equal(calls.mock.callCount(), 1)
})
