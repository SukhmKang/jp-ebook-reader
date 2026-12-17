import assert from 'node:assert/strict'
import test from 'node:test'
import { explainImageInJapanese, explainInJapanese } from '../src/utils/openai.js'

const delta = text => `data: ${JSON.stringify({ type: 'response.output_text.delta', delta: text })}\n\n`
const complete = 'data:{"type":"response.completed"}'

test('the VPS stream delivers split UTF-8 immediately, before completion', async t => {
  let stream
  const body = new ReadableStream({ start(controller) { stream = controller } })
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    assert.equal(url, 'https://api.sknitterinstance.com/reader/api/explain')
    assert.equal(options.method, 'POST')
    assert.equal(options.headers['Content-Type'], 'application/json')
    return new Response(body)
  })
  const chunks = []
  let received
  const first = new Promise(resolve => { received = resolve })
  const result = explainInJapanese('正面', '', chunk => { chunks.push(chunk); received() })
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

test('text keeps the passage, question, and recent context without repeating the page', async t => {
  const requests = []
  t.mock.method(globalThis, 'fetch', async (_, { body }) => {
    requests.push(JSON.parse(body))
    return new Response(delta('説明') + complete)
  })
  const recent = '𠮷' + '前'.repeat(2996) + '今の話'
  const story = '古い話' + recent
  await explainInJapanese('今', '今の話', () => {}, 'いつ？', story)
  await explainInJapanese('古い', '古い話', () => {}, '', story)
  await explainImageInJapanese('data:image/jpeg;base64,YWJj', () => {}, 'だれ？', story)
  assert.deepEqual(requests, [
    { paraText: '今', pageContext: '', userPrompt: 'いつ？', storyContext: recent },
    { paraText: '古い', pageContext: '古い話', userPrompt: '', storyContext: recent },
    { imageData: 'data:image/jpeg;base64,YWJj', userPrompt: 'だれ？', storyContext: story },
  ])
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
    await assert.rejects(explainInJapanese('話', null, () => {}), reason)
  }
})

test('closing the popup cancels a pending request, including for images', async t => {
  const fetch = t.mock.method(globalThis, 'fetch', (_, { signal }) => new Promise((_, reject) => {
    signal.addEventListener('abort', () => reject(signal.reason))
  }))
  const controller = new AbortController()
  const request = explainImageInJapanese('data:image/jpeg;base64,YWJj', () => {}, '', '', controller.signal)
  controller.abort()
  await assert.rejects(request, { name: 'AbortError' })
  await assert.rejects(explainInJapanese('話', '', () => {}, '', '', controller.signal), { name: 'AbortError' })
  assert.equal(fetch.mock.callCount(), 1)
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
  const text = explainInJapanese('話', '', () => expire())
  assert.equal(deadline, 25_000)
  await assert.rejects(text, /timed out/)
  const image = explainImageInJapanese('data:image/jpeg;base64,YWJj', () => {})
  assert.equal(deadline, 40_000)
  expire()
  await assert.rejects(image, /timed out/)
})
