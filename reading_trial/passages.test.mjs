import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import test from 'node:test'
import { fileURLToPath } from 'node:url'

const script = fileURLToPath(new URL('./passages.mjs', import.meta.url))
const para = text => ({ text, words: [{ text, bounding_box: { x: 400, y: 50, w: 25, h: 900 } }] })
const page = (...rows) => ({ width: 800, height: 1000, blocks: rows.map(text => ({ paragraphs: [para(text)] })) })

function run(t, pages, events, book = 'sample', filename = book) {
  const dir = mkdtempSync(join(tmpdir(), 'passages-'))
  t.after(() => rmSync(dir, { recursive: true }))
  const path = join(dir, 'book.json')
  writeFileSync(path, JSON.stringify({ filename, pages }))
  return spawnSync(process.execPath, [script], {
    input: JSON.stringify({ path, book, events }), encoding: 'utf8',
  })
}

function get(t, pages, events, book) {
  const r = run(t, pages, events, book)
  assert.equal(r.status, 0, r.stderr)
  assert.equal(r.stderr, '')
  return JSON.parse(r.stdout)
}

test('one-based page and inflected surface recover a sentence across a page boundary', t => {
  const pages = [page('駅まで歩い'), page('て行った。'), null, page('もう行った。')]
  const got = get(t, pages, [
    { id: 'a', page: 2, surface: '行った', term: '行く', reading: 'いく' },
    { id: 'b', page: 2, surface: '行った' },
    { id: 'c', page: 4, surface: '行った' },
  ])
  assert.deepEqual(got.a, {
    text: '駅まで歩いて【行った】。', sentence: '駅まで歩いて【行った】。', quality: 'exact', manga: false,
  })
  assert.deepEqual(got.b, got.a)
  assert.equal(got.c.text, 'もう【行った】。')
})

test('never guess the location or disclose alternative matches for an uncertain tap', t => {
  const got = get(t, [page('春の春。雨雨雨。', '今日も雨。')], [
    { id: 'twice', page: 1, surface: '春' },
    { id: 'separate', page: 1, surface: '雨' },
    { id: 'overlap', page: 1, surface: '雨雨' },
    { id: 'absent', page: 1, surface: '夏' },
    { id: 'invalid', page: 0, surface: '今日' },
    { id: 'manual', page: 1, surface: '今日', manual: true },
  ])
  for (const [key, item] of Object.entries(got)) {
    const quality = ['twice', 'separate', 'overlap'].includes(key) ? 'ambiguous' : 'missing'
    assert.deepEqual(item, { text: '', sentence: '', manga: false, quality })
  }
})

test('uses reader corrections and linked columns for the actual surface', t => {
  const column = (x, text) => ({
    text, words: Array.from(text, (ch, i) => ({ text: ch, bounding_box: { x, y: 50 + i * 50, w: 40, h: 48 } })),
  })
  const pages = [{ width: 460, height: 1200, blocks: [
    { paragraphs: [column(340, '今日は天気がいい。'), column(270, '朝。'.repeat(9) + 'そこに椅')] },
    { paragraphs: [column(200, '子に座る。目を閉じる。'), column(130, '話が始まった。')] },
  ] }]
  pages[29] = page('靴も靴も。')
  const got = get(t, pages, [
    { id: 'wrap', page: 1, surface: '椅子' }, { id: 'corrected', page: 30, surface: '鞄' },
  ], 'norwegian_wood')
  assert.match(got.wrap.text, /そこに【椅子】に座る。/)
  assert.equal(got.wrap.sentence, 'そこに【椅子】に座る。')
  assert.equal(got.corrected.text, '靴も【鞄】も。')
})

test('manga keeps adjacent bubbles separate and reserves the target markers', t => {
  const bubble = (...rows) => ({ manga: true, paragraphs: rows.map(para) })
  const got = get(t, [{ blocks: [bubble('【駅】'), bubble('少し', '待とう！'), bubble('うん')] }], [
    { id: 'bubble', page: 1, surface: '待とう' }, { id: 'cross', page: 1, surface: '待とう！うん' },
  ])
  assert.equal(got.bubble.text, '〔駅〕 少し 【待とう】！ うん')
  assert.equal(got.bubble.sentence, '少し 【待とう】！')
  assert.equal(got.bubble.manga, true)
  assert.equal(got.cross.quality, 'missing')
})

test('caps examples without cutting a supplementary character or the focused sentence', t => {
  const text = '𠮷'.repeat(200) + '。' + '西'.repeat(80) + 'に向かう。' + '𠮷'.repeat(200) + '遠く' + '𠮷'.repeat(200)
  const { a, b } = get(t, [page(text)], [
    { id: 'a', page: 1, surface: '向かう' }, { id: 'b', page: 1, surface: '遠く' },
  ])
  assert.ok(Array.from(a.text).length <= 120)
  assert.ok(Array.from(a.sentence).length <= 100)
  assert.ok(a.text.includes('西'.repeat(80) + 'に【向かう】。'))
  assert.equal(a.text.isWellFormed(), true)
  assert.match(b.sentence, /^…𠮷+【遠く】𠮷+…$/u)
  assert.equal(Array.from(b.sentence).length, 100)
})

test('rejects a mismatched book and does not reveal user input in diagnostics', t => {
  const result = run(t, [page('秘密。')], [{ id: 'one', page: 1, surface: '秘密' }], 'private-id', 'other-id')
  assert.notEqual(result.status, 0)
  assert.equal(result.stdout, '')
  assert.doesNotMatch(result.stderr, /秘密|private-id|other-id|book\.json/)
})

test('mixed script compounds keep the correct inflected end of the printed word', t => {
  for (const printed of ['あげよう', 'あげた']) {
    const { a } = get(t, [page('服を仕立て' + printed + '。')], [
      { id: 'a', page: 1, surface: '仕立て' },
    ])
    assert.equal(new Map(a.endings).get('あげる'), printed)
  }
})
