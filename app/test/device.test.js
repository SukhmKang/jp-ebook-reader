import assert from 'node:assert/strict'
import test from 'node:test'
import { API_BASE_URL } from '../src/utils/apiBase.js'
import { createDeviceClient } from '../src/utils/device.js'

const code = '000011112222'
const success = () => Response.json({ ok: true })
const unpaired = { name: 'PairingRequiredError' }

function memory() {
  let row
  return {
    async read() { return row },
    async update(fn) { row = fn(row); return row },
  }
}

test('lost pairing response keeps a pending token, but grants no access until confirmed', async t => {
  const store = memory()
  const device = createDeviceClient(store)
  let attempts = 0
  let pending
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    attempts++
    pending = await store.read()
    assert.equal(pending.paired, false)
    assert.match(pending.token, /^[0-9a-f]{64}$/)
    assert.deepEqual(Object.keys(pending).sort(), ['paired', 'token'])
    assert.equal(url, API_BASE_URL + '/api/pair')
    assert.equal(options.method, 'POST')
    assert.equal(options.headers.Authorization, 'Bearer ' + pending.token)
    assert.deepEqual(JSON.parse(options.body), { code })
    assert.equal(options.redirect, 'error')
    assert.equal(options.credentials, 'omit')
    assert.equal(options.cache, 'no-store')
    assert.equal(options.referrerPolicy, 'no-referrer')
    if (attempts === 1) throw new Error('lost response')
    return success()
  })
  await assert.rejects(device.pairDevice('0000 1111-2222'), /Try again with the same code/)
  const original = pending.token
  await assert.rejects(device.deviceToken(), unpaired)
  const reopened = createDeviceClient(store)
  assert.equal(await reopened.isPaired(), false)
  await reopened.pairDevice(code)
  assert.equal(await reopened.deviceToken(), original)
  assert.deepEqual(await store.read(), { paired: true, token: original })
  assert.equal(await createDeviceClient(store).deviceToken(), original)
  assert.equal(attempts, 2)
})

test('invalid, throttled and malformed responses never authorize a device', async t => {
  const store = memory()
  const device = createDeviceClient(store)
  const replies = [new Response('', { status: 401 }), new Response('', { status: 429 }),
    Response.json({}), new Response('<html></html>'), success()]
  const request = t.mock.method(globalThis, 'fetch', async () => replies.shift())
  await assert.rejects(device.pairDevice('a'.repeat(12)), /12-digit/)
  assert.equal(request.mock.callCount(), 0)
  await assert.rejects(device.pairDevice(code), /Check your code/)
  assert.equal(await store.read(), undefined)
  await assert.rejects(device.pairDevice(code), /Too many attempts/)
  await assert.rejects(device.pairDevice(code), /Try again/)
  await assert.rejects(device.pairDevice(code), /Try again/)
  await assert.rejects(device.deviceToken(), unpaired)
  await device.pairDevice(code)
  const token = await device.deviceToken()
  await device.pairDevice(code)
  assert.equal(request.mock.callCount(), 5)
  assert.equal(await device.deviceToken(), token)
})

test('a late rejection cannot clear a new pairing and remote revocation survives reload', async t => {
  const store = memory()
  const device = createDeviceClient(store)
  t.mock.method(globalThis, 'fetch', success)
  const events = []
  const stop = device.watchDevice(paired => events.push(paired))
  await device.pairDevice(code)
  const first = await device.deviceToken()
  await device.rejectDevice(first)
  await assert.rejects(createDeviceClient(store).deviceToken(), unpaired)
  await device.pairDevice('333344445555')
  const second = await device.deviceToken()
  assert.notEqual(first, second)
  await device.rejectDevice(first)
  assert.equal(await device.deviceToken(), second)
  stop()
  await device.rejectDevice(second)
  assert.deepEqual(events, [true, false, true])
})

test('self-revocation keeps the credential on network failure and clears it on confirmation', async t => {
  const device = createDeviceClient(memory())
  const replies = [success(), new Response('', { status: 503 }), success(), success(), new Response('', { status: 401 })]
  const request = t.mock.method(globalThis, 'fetch', async () => replies.shift())
  await device.pairDevice(code)
  const token = await device.deviceToken()
  await assert.rejects(device.unpairDevice(), /confirm revocation/)
  assert.equal(await device.deviceToken(), token)
  await device.unpairDevice()
  const [url, options] = request.mock.calls[2].arguments
  assert.equal(url, API_BASE_URL + '/api/unpair')
  assert.equal(options.headers.Authorization, 'Bearer ' + token)
  assert.equal(options.body, '{}')
  await assert.rejects(device.deviceToken(), unpaired)
  await device.pairDevice(code)
  await device.unpairDevice()
  await assert.rejects(device.deviceToken(), unpaired)
})

test('an initial storage failure does not consume the code', async t => {
  const device = createDeviceClient({ async update() { throw new Error('storage full') } })
  const request = t.mock.method(globalThis, 'fetch', success)
  await assert.rejects(device.pairDevice(code), /storage full/)
  assert.equal(request.mock.callCount(), 0)
})
