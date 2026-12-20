import { test } from 'node:test'
import assert from 'node:assert/strict'
import { EventEmitter } from 'node:events'
import { routes, streamAnswer } from '../src/stream.js'

const origin = 'https://jp-ebook-reader.pages.dev'
const env = { OPENROUTER_API_KEY: 'fake-key', EXPLAIN_PROVIDER: 'openrouter' }
const choice = (content, finish_reason = null) =>
  'data: ' + JSON.stringify({ choices: [{ delta: { content }, finish_reason }] }) + '\n\n'

test('short turns and questions with later clues prefer Terra while keeping deadlines and overrides', () => {
  const passage = { paraText: 'つまり。', focus: { text: 'つまり' }, followingContext: 'なるほど。' }
  const text = routes(false, env)
  const alternate = routes(false, env, passage)
  assert.deepEqual(alternate.map(p => p.model), ['openai/gpt-6.1-terra', 'openai/gpt-6-luna'])
  assert.deepEqual(alternate.map(p => p.firstMs), text.map(p => p.firstMs))
  const long = { ...passage, paraText: 'あ'.repeat(25) }
  assert.deepEqual(routes(false, env, long), text)
  for (const end of ['?', '？']) assert.deepEqual(routes(false, env, { ...long, paraText: long.paraText + end }), alternate)
  assert.deepEqual(routes(false, env, { ...passage, followingContext: '' }), text)
  assert.deepEqual(routes(false, env, { ...passage, focus: null }), text)
  assert.deepEqual(routes(true, env, passage), routes(true, env))
  assert.equal(routes(false, { ...env, READER_TEXT_MODEL: 'custom' }, passage)[0].model, 'custom')
})

function response() {
  const res = new EventEmitter()
  res.messages = []
  res.writeHead = (status, headers) => {
    res.headersSent = true
    res.headers = headers
    res.status = status
  }
  res.write = data => res.messages.push(JSON.parse(data.slice(6)))
  res.end = () => { res.finished = true }
  return res
}

test('OpenRouter emits Japanese deltas in the existing reader protocol', async t => {
  const res = response()
  const bytes = new TextEncoder().encode(': keepalive\n\n' + choice('雨') + choice('です', 'stop'))
  const split = bytes.indexOf(0xe9) + 1
  let request
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    request = { url, body: JSON.parse(options.body), headers: options.headers }
    return new Response(new ReadableStream({
      start(c) { c.enqueue(bytes.slice(0, split)); c.enqueue(bytes.slice(split)); c.close() },
    }))
  })
  await streamAnswer(res, origin, '日本語で', '雨だ', routes(false, env))
  assert.equal(request.url, 'https://openrouter.ai/api/v1/chat/completions')
  assert.equal(request.headers.Authorization, 'Bearer fake-key')
  assert.equal(request.body.model, 'openai/gpt-6-luna')
  assert.equal(request.body.reasoning.effort, 'minimal')
  assert.equal(request.body.messages[1].content, '雨だ')
  assert.equal(request.body.stream, true)
  assert.equal(res.headers['Access-Control-Allow-Origin'], origin)
  assert.equal(res.finished, true)
  assert.deepEqual(res.messages, [
    { type: 'response.output_text.delta', delta: '雨' },
    { type: 'response.output_text.delta', delta: 'です' }, { type: 'response.completed' },
  ])
})

test('a stalled first provider is cancelled before trying the second', async t => {
  const providers = routes(false, env)
  providers[0].firstMs = 15
  const attempts = []
  t.mock.method(globalThis, 'fetch', async (_, options) => {
    attempts.push(JSON.parse(options.body).model)
    if (attempts.length === 2) return new Response(choice('晴れ', 'stop'))
    return new Response(new ReadableStream({
      start(c) {
        c.enqueue(new TextEncoder().encode(': waiting\n\n'))
        options.signal.addEventListener('abort', () => c.error(new Error('deadline')))
      },
    }))
  })
  const res = response()
  await streamAnswer(res, origin, '日本語で', '晴れ', providers)
  assert.deepEqual(attempts, ['openai/gpt-6-luna', 'openai/gpt-6.1-terra'])
  assert.equal(res.messages[0].delta, '晴れ')
  assert.equal(res.listenerCount('close'), 0)
})

test('image fallback preserves the selected image, question and context', async t => {
  const input = [{ role: 'user', content: [
    { type: 'input_text', text: '先週の雨。なぜ？' },
    { type: 'input_image', image_url: 'data:image/png;base64,YWJj', detail: 'high' },
  ] }]
  const attempts = []
  t.mock.method(globalThis, 'fetch', async (_, options) => {
    attempts.push(JSON.parse(options.body))
    return attempts.length === 1 ? new Response(null, { status: 503 }) : new Response(choice('雨', 'stop'))
  })
  await streamAnswer(response(), origin, '日本語で', input, routes(true, env))
  assert.deepEqual(attempts.map(r => r.model), ['openai/gpt-6.2-sol', 'openai/gpt-6.1-terra'])
  assert.deepEqual(attempts[1].messages[1].content, [
    { type: 'text', text: '先週の雨。なぜ？' },
    { type: 'image_url', image_url: { url: input[0].content[1].image_url, detail: 'high' } },
  ])
})

test('never mixes two models after the first token or hides a broken stream', async t => {
  const res = response()
  const mock = t.mock.method(globalThis, 'fetch', async () => new Response(choice('雨')))
  await streamAnswer(res, origin, '日本語で', '雨', routes(false, env))
  assert.equal(mock.mock.callCount(), 1)
  assert.equal(res.messages.at(-1).type, 'error')
  assert.equal(res.finished, true)
})

test('empty providers do not return an empty 200', async t => {
  t.mock.method(globalThis, 'fetch', async () => new Response(choice('', 'stop')))
  const res = response()
  await assert.rejects(streamAnswer(res, origin, '日本語で', '雨', routes(false, env)))
  assert.equal(res.headersSent, undefined)
})

test('closing a popup aborts upstream without starting another request', async t => {
  const res = response()
  const mock = t.mock.method(globalThis, 'fetch', async (_, { signal }) => {
    res.destroyed = true
    res.emit('close')
    signal.throwIfAborted()
    throw new Error('Unexpected open connection')
  })
  await streamAnswer(res, origin, '日本語で', '雨', routes(false, env))
  assert.equal(mock.mock.callCount(), 1)
  assert.equal(mock.mock.calls[0].arguments[1].signal.aborted, true)
  assert.equal(res.headersSent, undefined)
})
