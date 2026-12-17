import assert from 'node:assert/strict'
import test from 'node:test'
import { occurrences } from '../scripts/build_rerank_requests.js'
import { printedReading } from '../src/utils/furigana.js'
import { applyOcrCorrections } from '../src/utils/ocrCorrections.js'
import { readRepair } from '../src/utils/ocrRepair.js'
import { hitTest, pageTargets, readingParagraphs } from '../src/utils/ocrTap.js'
import { parseOcrJson } from '../src/utils/r2.js'
import { lookupTap } from '../src/utils/readerLookup.js'
import { LOOKUP_VERSION, SENSE_MODEL, senseKey } from '../src/utils/senseSelection.js'

function annotation(base, text, start = 0, confidence = 0.98) {
  return { start, end: start + base.length, base, text, confidence,
    bounding_box: { x: 32, y: 30, w: 8, h: 40 } }
}
function word(text, y = 10, x = 10) {
  return { text, bounding_box: { x, y, w: 20, h: 20 * Array.from(text).length } }
}
function book(words, ruby) {
  const text = words.map(w => w.text).join('')
  const paragraph = { text, words }
  if (ruby) paragraph.ruby = ruby
  return {
    filename: 'manga',
    pages: [{ width: 200, height: 200, full_text: text,
      blocks: [{ manga: true, paragraphs: [paragraph] }] }],
  }
}
function entry(id, headword, readings, pos = ['n']) {
  return { id, headword, readings, pos,
    senses: [1, 2].map(n => ({ id: id + ':' + n, glosses: [headword + n], pos })) }
}
const dict = {
  __meta__: { sourceSha256: 'sha' },
  人気: [entry('0', '人気', ['にんき']), entry('1', '人気', ['ひとけ', 'ひとげ'])],
  明日: [entry('2', '明日', ['あした', 'あす'])],
  本気: [entry('3', '本気', ['ほんき'])],
  通る: [entry('4', '通る', ['とおる'], ['v5r'])],
  通う: [entry('5', '通う', ['かよう'], ['v5u'])],
  気: [entry('6', '気', ['き'])],
}
const tokenizer = {
  tokenize: text => [{ surface_form: text, basic_form: text, pos: '名詞', reading: 'ニンキ' }],
}
function scored(raw, row) {
  const saved = { target: row.target, key: row.key, lookupVersion: LOOKUP_VERSION,
    id: row.candidates[1].id, score: 0.9, second: 0.1 }
  const w = raw.pages[0].blocks[0].paragraphs[0].words[row.wordIndex]
  if (row.wordOffset) w.sense_rankings = { [row.wordOffset]: saved }
  else w.sense_ranking = saved
  raw.sense_reranker = { model: SENSE_MODEL, lookupVersion: LOOKUP_VERSION,
    dictionarySha256: 'sha', revision: 1, occurrenceCount: 1 }
  return parseOcrJson('manga', raw).pages[0]
}

test('the base and its furigana share a saved in-box decision, even without a tokenizer', () => {
  const raw = book([word('𠮷人'), word('気', 50)], [annotation('人気', 'ひとけ', 2)])
  const rows = [...occurrences(raw, dict, null)]
  assert.equal(rows.length, 1)
  const [row] = rows
  assert.deepEqual([row.target, row.reading, row.context, row.wordIndex, row.wordOffset, row.charOffset],
    ['人気', 'ひとけ', '𠮷人気', 0, 2, 1])
  assert.deepEqual(row.candidates.map(c => c.id), ['1:1', '1:2'])
  const page = scored(raw, row)
  assert.equal(page.blocks[0].manga, true)
  const targets = pageTargets(page)
  assert.equal(targets.length, 3)
  for (const scale of [0.2, 1, 3]) {
    for (const [x, y] of [[20, 40], [20, 60], [33, 31], [36, 50], [39, 69]]) {
      const tap = hitTest(targets, x, y, scale, scale)
      assert.equal(tap.paraText, '𠮷人気')
      assert.equal(tap.ruby[0].text, 'ひとけ')
      const [match] = lookupTap(dict, null, tap)
      assert.equal(match.span, '人気')
      assert.equal(match.offset, 2)
      assert.equal(match.groups[0].entries[0].contextualSenseId, '1:2')
      assert.deepEqual(match.groups[0].entries.map(e => e.id), ['1', '0'])
    }
  }
  const tap = hitTest(targets, 20, 60, 1, 1)
  assert.equal(lookupTap(dict, null, { ...tap, exact: true })[0].span, '気')
})

test('a direct main glyph wins an overlap, and ruby never competes outside its own box', () => {
  const raw = book([word('人気', 30), word('気', 30, 39)], [annotation('人気', 'ひとけ')])
  const targets = pageTargets(raw.pages[0])
  for (const order of [targets, targets.slice().reverse()]) {
    assert.equal(hitTest(order, 38, 40, 0.2, 0.2).hitOffset, 0)
    assert.equal(hitTest(order, 39.5, 40, 0.2, 0.2).hitOffset, 2)
    assert.equal(hitTest(order, 41, 54, 0.5, 0.5).hitOffset, 2)
  }
})

test('confident printed kana beats a tokenizer guess without changing legacy output', () => {
  const base = book([word('人気')])
  const legacy = [...occurrences(base, dict, tokenizer)][0]
  assert.equal(legacy.key, 'baeba2dc749c0ec0')
  assert.equal(legacy.key, senseKey('sha', '人気', 0, '人気', ['0:2', '0:1']))
  const weak = book([word('人気')], [annotation('人気', 'ひとけ', 0, 0.8)])
  assert.deepEqual([...occurrences(weak, dict, tokenizer)], [legacy])
  const strong = book([word('人気')], [annotation('人気', 'ヒトケ')])
  const [row] = [...occurrences(strong, dict, tokenizer)]
  assert.equal(row.reading, 'ヒトケ')
  assert.deepEqual(row.candidates.map(c => c.id), ['1:1', '1:2'])
  const page = scored(strong, row)
  const tap = hitTest(pageTargets(page), 35, 35, 1, 1)
  assert.equal(lookupTap(dict, tokenizer, tap)[0].groups[0].entries[0].contextualSenseId, '1:2')
  assert.equal(lookupTap(dict, tokenizer, { ...tap, manual: true })[0].ranking, null)
})

test('reading changes invalidate a Jev star even if the eligible IDs are identical', () => {
  const raw = book([word('明日')], [annotation('明日', 'あす')])
  const row = [...occurrences(raw, dict, tokenizer)][0]
  const page = scored(raw, row)
  function result() {
    return lookupTap(dict, tokenizer, hitTest(pageTargets(page), 36, 40, 1, 1))[0]
  }
  assert.equal(result().groups[0].entries[0].contextualSenseId, '2:2')
  assert.deepEqual(result().groups[0].entries[0].readings, ['あす', 'あした'])
  assert.deepEqual(dict.明日[0].readings, ['あした', 'あす'])
  page.blocks[0].paragraphs[0].ruby[0].text = 'あした'
  assert.equal(result().ranking, null)
  assert.deepEqual(result().groups[0].entries[0].readings, ['あした', 'あす'])
})

test('okurigana and multiple annotations compose complete readings without splitting ruby', () => {
  const ruby = [annotation('申', 'もう'), annotation('込', 'こ', 2)]
  assert.equal(printedReading(ruby, 0, '申し込んだ'), 'もうしこんだ')
  assert.equal(printedReading(ruby.slice(0, 1), 0, '申し込んだ'), null)
  assert.equal(printedReading([annotation('明日', 'あす')], 0, '明'), null)
  assert.equal(printedReading([annotation('明日', 'あす')], 1, '日'), null)
  for (const [reading, expected] of [['かよ', '通う'], ['とお', '通る']]) {
    const raw = book([word('通った')], [annotation('通', reading)])
    const [row] = [...occurrences(raw, dict, tokenizer)]
    assert.equal(row.reading, reading + 'った')
    assert.equal(row.candidates.length, 2)
    const tap = hitTest(pageTargets(scored(raw, row)), 35, 35, 1, 1)
    const [match] = lookupTap(dict, tokenizer, tap)
    assert.equal(match.groups[0].term, expected)
    assert.equal(match.ranking.id, row.candidates[1].id)
  }
})

test('an unsupported author reading stays visible without steering or starring a literal entry', () => {
  const raw = book([word('本気')], [annotation('本気', 'マジ')])
  const page = parseOcrJson('manga', raw).pages[0]
  const tap = hitTest(pageTargets(page), 35, 31, 1, 1)
  assert.equal(tap.ruby[0].text, 'マジ')
  assert.deepEqual([...occurrences(raw, dict, tokenizer)], [])
  const [match] = lookupTap(dict, tokenizer, tap)
  assert.equal(match.groups[0].entries[0].readings[0], 'ほんき')
  assert.equal(match.ranking, null)
})

test('an older dictionary missing the complete base can still open its second character', () => {
  const raw = book([word('人気', 30)], [annotation('人気', 'ひとけ')])
  const tap = hitTest(pageTargets(raw.pages[0]), 20, 60, 1, 1)
  const legacy = { 人: [{ reading: 'ひと' }], 気: [{ reading: 'き' }] }
  assert.equal(lookupTap(legacy, null, tap)[0].span, '気')
  legacy.人気 = [{ reading: 'にんき' }, { reading: 'ひとけ' }]
  assert.equal(lookupTap(legacy, null, tap)[0].groups[0].entries[0].reading, 'ひとけ')
})

test('ruby imports follow text offsets even when OCR reports horizontal order first', () => {
  const reversed = [annotation('込', 'こ', 2), annotation('申', 'もう')]
  const raw = book([word('申し込む')], reversed)
  const imported = parseOcrJson('manga', raw)
  const [row] = readingParagraphs(imported.pages[0])
  assert.equal(printedReading(row.ruby, 0, row.text), 'もうしこむ')
  assert.deepEqual(reversed.map(r => r.start), [2, 0])
})

test('malformed ruby cannot replace a downloaded or repaired book', () => {
  const good = annotation('人気', 'ひとけ')
  for (const bad of [null, [null], [good, good], ...[
    { start: -1 }, { end: 3 }, { base: '人' }, { text: 'X' }, { confidence: 1.1 },
    { bounding_box: { ...good.bounding_box, x: 199 } }, { bounding_box: null },
  ].map(change => [{ ...good, ...change }])]) {
    const raw = book([word('人気')])
    raw.pages[0].blocks[0].paragraphs[0].ruby = bad
    assert.throws(() => parseOcrJson('manga', raw), /furigana/)
    assert.throws(() => readRepair(raw, 'manga', 1, 0), /usable/)
  }
  const broken = book([word('𠮷')], [annotation('𠮷'[0], 'よし')])
  assert.throws(() => parseOcrJson('manga', broken), /furigana/)
})

test('eliding duplicate OCR rebases readings and drops annotations on the removed copy', () => {
  const raw = book([word('ここ'), word('です', 50), word('か', 90), word('です', 50),
    word('か', 90), word('人気', 110)], [annotation('です', 'です', 5), annotation('人気', 'にんき', 8)])
  const [page] = applyOcrCorrections('manga', raw.pages)
  const [row] = readingParagraphs(page)
  assert.equal(row.text, 'ここですか人気')
  assert.deepEqual(row.ruby, [annotation('人気', 'にんき', 5)])
})
