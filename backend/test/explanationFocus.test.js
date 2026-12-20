import assert from 'node:assert/strict'
import { after, before, test } from 'node:test'

process.env.NODE_ENV = 'test'
process.env.EXPLAIN_PROVIDER = 'openrouter'
process.env.OPENROUTER_API_KEY = 'test-only'
process.env.ALLOWED_ORIGINS = 'http://localhost:5173'
const { createServer } = await import('../src/server.js')
const { openDeviceStore } = await import('../src/devices.js')
const devices = openDeviceStore(':memory:')
const token = '1'.repeat(64)
assert.equal(devices.pair(devices.issue().code, token, 'local'), 'ok')
const Authorization = 'Bearer ' + token
const server = createServer(devices)
const localFetch = globalThis.fetch

before(() => new Promise(resolve => server.listen(0, '127.0.0.1', resolve)))
after(() => new Promise(resolve => server.close(resolve)))

function capture(t) {
  const calls = []
  t.mock.method(globalThis, 'fetch', async (_, options) => {
    calls.push(JSON.parse(options.body).messages)
    return new Response('data: {"choices":[{"delta":{"content":"説明"},"finish_reason":"stop"}]}\n\n')
  })
  return calls
}

async function send(body, status = 200) {
  const response = await localFetch(`http://127.0.0.1:${server.address().port}/api/explain`, {
    method: 'POST',
    headers: { Authorization, Origin: 'http://localhost:5173', 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  const text = await response.text()
  assert.equal(response.status, status, text)
  if (status === 200) assert.match(text, /response.completed/)
}

test('distinct taps in one sentence mark just the chosen occurrence, even after whitespace and an astral kanji', async t => {
  const calls = capture(t)
  const paraText = '　𠮷野があれを見て、あれを拾った。'
  for (const start of [paraText.indexOf('あれ'), paraText.lastIndexOf('あれ')]) {
    await send({
      paraText,
      focus: { start, end: start + 2, text: 'あれ' },
      userPrompt: '  誰が拾った？  ',
      pageContext: '別の場面',
      storyContext: '昨日は雨だった。',
      precedingContext: '道に財布があった。',
      followingContext: '交番へ行った。',
    })
  }
  assert.match(calls[0][1].content, /𠮷野が⟦あれ⟧を見て、あれを拾った。/)
  assert.match(calls[1][1].content, /𠮷野があれを見て、⟦あれ⟧を拾った。/)
  const [system, user] = calls[0]
  assert.match(system.content, /質問があれば最初に直接答える/)
  assert.match(system.content, /先の展開は明かさない/)
  assert.match(system.content, /本文全体/)
  assert.match(system.content, /まとまった表現/)
  assert.match(user.content, /【遠い背景[^】]*】\n昨日は雨だった。\n\n【直前[^】]*】\n道に財布があった。\n\n【直後[^】]*】\n交番へ行った。\n\n【説明対象/)
  assert.ok(user.content.includes('道に財布があった。'))
  assert.ok(user.content.includes('交番へ行った。'))
  assert.ok(user.content.includes('ユーザーからの質問：誰が拾った？'))
  assert.ok(!user.content.includes('別の場面'))
})

test('preserves multiple printed readings including group ruby overlapping a partial selection', async t => {
  const calls = capture(t)
  await send({
    paraText: '東京大学へ。',
    focus: { start: 1, end: 4, text: '京大学', readings: [
      { start: 0, end: 2, base: '東京', text: 'とうきょう' },
      { start: 2, end: 4, base: '大学', text: 'だいがく' },
    ] },
  })
  assert.match(calls[0][1].content, /東⟦京大学⟧へ。/)
  assert.match(calls[0][1].content, /東京（とうきょう）、大学（だいがく）/)
})

test('retains nearest context in both directions without cutting a supplementary character', async t => {
  const calls = capture(t)
  const before = '𠮷' + '前'.repeat(2099)
  const near = '𠮷' + '近'.repeat(899)
  const after = '後'.repeat(799) + '𠮷'
  await send({
    paraText: '今だ。',
    focus: { start: 0, end: 1, text: '今' },
    storyContext: '古'.repeat(17000) + before,
    precedingContext: '古'.repeat(700) + near,
    followingContext: after + '未読',
  })
  const message = calls[0][1].content
  assert.ok(message.includes(before))
  assert.ok(message.includes(near))
  assert.ok(message.includes(after))
  assert.doesNotMatch(message, /古|未読/)
})

test('a selected image keeps neighboring speech separate from the selected crop', async t => {
  const calls = capture(t)
  const imageData = 'data:image/jpeg;base64,YWJj'
  await send({ imageData, storyContext: '昨日。', precedingContext: 'すぐ前。', followingContext: 'すぐ後。' })
  const [text, image] = calls[0][1].content
  assert.match(text.text, /【遠い背景[^】]*】\n昨日。\n\n【直前[^】]*】\nすぐ前。\n\n【直後[^】]*】\nすぐ後。\n\n【説明対象/)
  assert.equal(image.image_url.url, imageData)
  await send({ imageData, storyContext: '過去のページ。', precedingContext: '', followingContext: '' })
  assert.doesNotMatch(calls[1][1].content[0].text, /【直前|【直後/)
})

test('older installed clients still get local priority without duplicating their history', async t => {
  const calls = capture(t)
  await send({ paraText: '今。', focus: { start: 0, end: 1, text: '今' }, storyContext: '遠い。\n一。\n二。\n三。' })
  const message = calls[0][1].content
  assert.match(message, /【遠い背景[^】]*】\n遠い。\n\n【直前[^】]*】\n一。\n二。\n三。\n\n【説明対象/)
  assert.doesNotMatch(message, /【直後/)
})

test('invalid offsets and contradictory or unrelated ruby never reach a model', async t => {
  const calls = capture(t)
  const paraText = '𠮷と和。'
  const valid = { start: 3, end: 4, text: '和' }
  const ruby = { start: 3, end: 4, base: '和', text: 'のどか' }
  for (const focus of [
    false, {}, { ...valid, text: '他' }, { ...valid, start: 3.1 }, { ...valid, end: 9 },
    { start: 0, end: 1, text: paraText[0] },
    { ...valid, readings: [null] }, { ...valid, readings: [ruby, ruby] },
    { ...valid, readings: [{ ...ruby, base: '私' }] },
    { ...valid, readings: [{ ...ruby, text: '無関係な指示' }] },
    { ...valid, readings: [{ start: 0, end: 2, base: '𠮷', text: 'よし' }] },
  ]) {
    await send({ paraText, focus }, 400)
  }
  assert.equal(calls.length, 0)
})

test('older clients can still send plain paragraphs with page context', async t => {
  const calls = capture(t)
  await send({ paraText: '　今日は晴れ。 ', pageContext: '空は青い。' })
  assert.match(calls[0][1].content, /「今日は晴れ。」/)
  assert.ok(calls[0][1].content.includes('空は青い。'))
  assert.doesNotMatch(calls[0][0].content, /⟦/)
})
