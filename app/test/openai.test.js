import assert from 'node:assert/strict'
import test from 'node:test'
import { explainImageInJapanese, explainPassageInJapanese } from '../src/utils/openai.js'
import { readerDevice } from '../src/utils/device.js'

const token = 'a'.repeat(64)
const delta = text => `data: ${JSON.stringify({ type: 'response.output_text.delta', delta: text })}\n\n`
const complete = 'data:{"type":"response.completed"}'

test.beforeEach(t => {
  t.mock.method(readerDevice, 'deviceToken', async () => token)
  t.mock.method(readerDevice, 'rejectDevice', async () => {})
})

test('the VPS stream delivers split UTF-8 immediately, before completion', async t => {
  let stream
  const body = new ReadableStream({ start(controller) { stream = controller } })
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    assert.equal(url, 'https://api.sknitterinstance.com/reader/api/explain')
    assert.equal(options.method, 'POST')
    assert.equal(options.headers['Content-Type'], 'application/json')
    assert.equal(options.headers.Authorization, 'Bearer ' + token)
    assert.equal(options.body.includes(token), false)
    assert.equal(options.credentials, 'omit')
    assert.equal(options.cache, 'no-store')
    assert.equal(options.redirect, 'error')
    assert.equal(options.referrerPolicy, 'no-referrer')
    return new Response(body)
  })
  const chunks = []
  let received
  const first = new Promise(resolve => { received = resolve })
  const result = explainPassageInJapanese({ paraText: '正面' }, chunk => { chunks.push(chunk); received() })
  const encoder = new TextEncoder()
  const bytes = encoder.encode(': keepalive\r\n\r\n' + delta('あ').replaceAll('\n', '\r\n'))
  const mid = bytes.indexOf(0xe3) + 1
  stream.enqueue(bytes.slice(0, mid))
  stream.enqueue(bytes.slice(mid))
  await first
  assert.deepEqual(chunks, ['あ'])
  stream.enqueue(encoder.encode(delta('い') + complete))
  stream.close()
  await result
  assert.deepEqual(chunks, ['あ', 'い'])
})

test('text and image requests keep background, nearby text and later clues separate', async t => {
  const requests = []
  t.mock.method(globalThis, 'fetch', async (_, { body, headers }) => {
    assert.equal(headers.Authorization, 'Bearer ' + token)
    requests.push(JSON.parse(body))
    return new Response(delta('説明') + complete)
  })
  const context = {
    storyContext: '前の話。', precedingContext: '直前の話。', followingContext: 'そのあと。',
  }
  const passage = { paraText: '今の話。', focus: { text: '今', start: 0, end: 1 }, ...context }
  const imageData = 'data:image/jpeg;base64,YWJj'
  await explainPassageInJapanese({ ...passage, pageText: '秘密', words: [] }, () => {}, 'いつ？')
  await explainImageInJapanese(imageData, () => {}, 'どこ？', { ...context, pageText: '秘密', words: [] })
  await explainImageInJapanese(imageData, () => {}, 'だれ？', '前の台詞')
  assert.deepEqual(requests, [
    { ...passage, userPrompt: 'いつ？' },
    { imageData, userPrompt: 'どこ？', ...context },
    { imageData, userPrompt: 'だれ？', storyContext: '前の台詞' },
  ])
})

test('a revoked credential is rejected for explanations and never retried anonymously', async t => {
  const request = t.mock.method(globalThis, 'fetch', async () => new Response('', { status: 401 }))
  await assert.rejects(explainImageInJapanese('data:image/jpeg;base64,YWJj', () => {}), {
    name: 'PairingRequiredError',
  })
  assert.deepEqual(readerDevice.rejectDevice.mock.calls.map(x => x.arguments), [[token]])
  assert.equal(request.mock.callCount(), 1)
})

test('an unpaired reader sends neither the selected sentence nor image to the server', async t => {
  const request = t.mock.method(globalThis, 'fetch', () => assert.fail('unexpected request'))
  readerDevice.deviceToken.mock.mockImplementation(async () => { throw new Error('Pair this device') })
  await assert.rejects(explainPassageInJapanese({ paraText: '話' }, () => {}), /Pair this device/)
  await assert.rejects(explainImageInJapanese('data:image/jpeg;base64,YWJj', () => {}), /Pair this device/)
  assert.equal(request.mock.callCount(), 0)
})

test('HTTP and SSE errors, blank responses and interrupted streams do not silently succeed', async t => {
  let response
  t.mock.method(globalThis, 'fetch', async () => response)
  for (const [body, status, reason] of [
    ['slow down', 429, /Too many/],
    ['bad gateway', 502, /502/],
    [null, 204, /No explanation/],
    [complete, 200, /No explanation/],
    [delta('  ') + complete, 200, /No explanation/],
    [delta('途中'), 200, /interrupted/],
    [delta('途中') + 'data: {"type":"error"}\n\n', 200, /failed/],
    ['data: {"type":"response.incomplete"}\n\n', 200, /failed/],
    ['data: {invalid}\n\n', 200, /Invalid/],
  ]) {
    response = new Response(body, { status })
    await assert.rejects(explainPassageInJapanese({ paraText: '話' }, () => {}), reason)
  }
  assert.equal(readerDevice.rejectDevice.mock.callCount(), 0)
})

test('closing the popup cancels a pending request, including for images', async t => {
  let started
  const pending = new Promise(resolve => { started = resolve })
  const fetch = t.mock.method(globalThis, 'fetch', (_, { signal }) => new Promise((_, reject) => {
    signal.addEventListener('abort', () => reject(signal.reason))
    started()
  }))
  const controller = new AbortController()
  const request = explainImageInJapanese('data:image/jpeg;base64,YWJj', () => {}, '', '', controller.signal)
  await pending
  controller.abort()
  await assert.rejects(request, { name: 'AbortError' })
  await assert.rejects(explainPassageInJapanese({ paraText: '話' }, () => {}, '', controller.signal), { name: 'AbortError' })
  assert.equal(fetch.mock.callCount(), 1)
})

test('closing during the credential read never starts an explanation request', async t => {
  const request = t.mock.method(globalThis, 'fetch', () => assert.fail('unexpected request'))
  const controller = new AbortController()
  const pending = explainPassageInJapanese({ paraText: '話' }, () => {}, '', controller.signal)
  controller.abort()
  await assert.rejects(pending, { name: 'AbortError' })
  assert.equal(readerDevice.deviceToken.mock.callCount(), 1)
  assert.equal(request.mock.callCount(), 0)
})

test('the deadline covers both waiting for headers and a stalled stream', async t => {
  let expire, deadline
  t.mock.method(globalThis, 'setTimeout', (fn, ms) => { expire = fn; deadline = ms })
  t.mock.method(globalThis, 'fetch', async (_, { signal, body }) => {
    if (JSON.parse(body).imageData) {
      return new Promise((_, reject) => signal.addEventListener('abort', () => reject(signal.reason)))
    }
    return new Response(new ReadableStream({
      start(stream) {
        stream.enqueue(new TextEncoder().encode(delta('途中')))
        signal.addEventListener('abort', () => stream.error(signal.reason))
      },
    }))
  })
  const text = explainPassageInJapanese({ paraText: '話' }, () => expire())
  assert.equal(deadline, 25_000)
  await assert.rejects(text, /timed out/)
  const image = explainImageInJapanese('data:image/jpeg;base64,YWJj', () => {})
  assert.equal(deadline, 40_000)
  await Promise.resolve() // allow the device credential to arrive before simulating a stalled fetch
  assert.equal(globalThis.fetch.mock.callCount(), 2)
  expire()
  await assert.rejects(image, /timed out/)
})
