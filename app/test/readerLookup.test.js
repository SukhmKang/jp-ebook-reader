import assert from 'node:assert/strict'
import test from 'node:test'
import { fileURLToPath } from 'node:url'
import kuromoji from 'kuromoji'
import { lookupTap, buildLookupResults } from '../src/utils/readerLookup.js'
import { hitTest, pageTargets, paragraphWords, readingParagraphs } from '../src/utils/ocrTap.js'

const tokenizer = await new Promise((resolve, reject) => {
  const dicPath = fileURLToPath(new URL('../public/kuromoji', import.meta.url))
  kuromoji.builder({ dicPath }).build((err, t) => err ? reject(err) : resolve(t))
})

function entry(headword, pos, reading, senses = [pos]) {
  return {
    headword, id: headword + reading, pos, readings: [reading],
    senses: senses.map((classes, index) => ({
      id: headword + reading + index, pos: classes, glosses: ['sense ' + index],
    })),
  }
}

const dict = {
  __meta__: { sourceSha256: 'sha' },
  が: [entry('絵', ['n'], 'が'), entry('が', ['prt'], 'が')],
  た: [entry('他', ['n'], 'た'), entry('た', ['aux-v'], 'た')],
  そして: [entry('而して', ['conj'], 'そして')],
  っていう: [entry('って言う', ['conj'], 'っていう')],
  いた: [entry('板', ['n'], 'いた')],
  いる: [entry('要る', ['v5r'], 'いる'), entry('居る', ['v1', 'aux-v'], 'いる', [['v1'], ['aux-v', 'v1']])],
  人: [entry('人', ['suf'], 'じん'), entry('人', ['n'], 'ひと')],
  話: [entry('話', ['n'], 'はなし')],
  話をする: [entry('話をする', ['exp', 'vs-i'], 'はなしをする')],
  さんが: [entry('参賀', ['n'], 'さんが')],
  さん: [entry('さん', ['suf'], 'さん')],
  しん: [entry('新', ['n'], 'しん')],
  しんと: [entry('しんと', ['vs'], 'しんと')],
  革: [entry('革', ['n'], 'かわ')],
  鞄: [entry('鞄', ['n'], 'かばん')],
  女の子: [entry('女の子', ['n'], 'おんなのこ')],
  子: [entry('子', ['n'], 'こ')],
}

function tap(paraText, text, overrides = {}) {
  return lookupTap(dict, tokenizer, { paraText, text, charOffset: paraText.indexOf(text), ...overrides })
}
function first(matches) {
  return matches[0].groups[0].entries[0]
}
function prediction(target, scores, lookupVersion = 2) {
  return { target, lookupVersion, dictionarySha256: 'sha', senses: scores.map(([id, score]) => ({ id, score })) }
}

test('context identifies grammatical kana, including entries dropped by the old content filter', () => {
  assert.equal(first(tap('雨が降った', 'が')).headword, 'が')
  assert.equal(first(tap('読んだ本を見た', 'た')).headword, 'た')
  assert.equal(first(tap('そして帰った', 'そして')).headword, '而して')
  assert.equal(first(tap('好きっていう', 'っていう')).headword, 'って言う')
})

test('an idiom and its shorter noun remain selectable, while さんが avoids 参賀', () => {
  const matches = tap('話をしていた', '話')
  assert.equal(matches[0].span, '話をしていた')
  assert.ok(matches.some(m => m.span === '話'))
  assert.equal(first(tap('レイコさんが来た', 'さん')).headword, 'さん')
  assert.equal(first(tap('しんとしていた', 'しん')).headword, 'しんと')
})

test('retired model scores never override contextual readings in cached books', () => {
  const rank = prediction('人', [['人じん0', 0.51], ['人ひと0', 0.49]])
  const match = tap('あの人は', '人', { senseRanking: rank })
  assert.equal(first(match).contextualSenseId, undefined)
  assert.equal(first(match).readings[0], 'ひと')
  for (const change of [{ target: '別' }, { dictionarySha256: 'different' }, { lookupVersion: 3 }]) {
    const other = tap('あの人は', '人', { senseRanking: { ...rank, ...change } })
    assert.equal(first(other).contextualSenseId, undefined)
  }
})

test('width normalization keeps original printed spans and punctuation boundaries', () => {
  const words = { ガラス: [entry('ガラス', ['n'], 'ガラス')], Ｔシャツ: [entry('Ｔシャツ', ['n'], 'ティーシャツ')] }
  assert.equal(buildLookupResults(words, 'ｶﾞﾗｽの')[0].span, 'ｶﾞﾗｽ')
  assert.equal(buildLookupResults(words, 'Tシャツ')[0].term, 'Ｔシャツ')
  assert.deepEqual(buildLookupResults(words, '。ガラス'), [])
  assert.equal(lookupTap({ 靴: [{ reading: 'くつ' }] }, null, { text: '靴' })[0].span, '靴')
})

test('tap resolution favors ink over adjacent padding regardless of paint order', () => {
  const words = ['靴', 'も', '鞄'].map((text, i) => ({ text, bounding_box: { x: 10, y: i * 8, w: 7, h: 8 } }))
  const page = { width: 50, height: 50, blocks: [{ paragraphs: [{ text: '靴も鞄', words }] }] }
  const targets = pageTargets(page)
  for (const order of [targets, targets.slice().reverse()]) {
    assert.equal(hitTest(order, 14, 6, 0.5, 0.5).text, '靴')
    assert.equal(hitTest(order, 14, 12, 0.5, 0.5).text, 'も')
    assert.equal(hitTest(order, 14, 23, 0.5, 0.5).text, '鞄')
    assert.equal(hitTest(order, 48, 23, 0.5, 0.5), null)
  }
  assert.equal(readingParagraphs(null).length, 0)
})

test('taps inside combined boxes work vertically, horizontally and without a tokenizer', () => {
  for (const [w, h, x, y] of [[10, 20, 5, 15], [20, 10, 15, 5]]) {
    const word = { text: '革鞄', bounding_box: { x: 0, y: 0, w, h } }
    const tap = hitTest([{ word, charOffset: 0, paraText: '革鞄' }], x, y, 1, 1)
    for (const t of [tokenizer, null]) assert.equal(first(lookupTap(dict, t, tap)).headword, '鞄')
  }
  assert.equal(first(tap('女の子', '子')).headword, '女の子')
  assert.equal(first(tap('女の子', '子', { exact: true })).headword, '子')
})

test('hit offsets count UTF-16 positions even after supplementary characters', () => {
  const word = { text: '𠮷人', bounding_box: { x: 0, y: 0, w: 10, h: 20 } }
  const words = paragraphWords({ text: word.text, words: [word] })
  const input = hitTest([{ ...words[0], words, paraText: word.text }], 5, 15, 1, 1)
  assert.equal(input.hitOffset, 2)
  assert.equal(lookupTap(dict, null, { ...input, exact: true })[0].span, '人')
})

test('older print spellings keep the scanned text while matching modern dictionary forms', () => {
  for (const [source, term, pos] of [
    ['穏か', '穏やか', 'adj-na'], ['膨んだ', '膨らむ', 'v5m'],
    ['閉った', '閉まる', 'v5r'], ['停った', '停まる', 'v5r'], ['謝まった', '謝る', 'v5r'], ['ピツァ', 'ピッツァ', 'n'],
  ]) {
    const [match] = buildLookupResults({ [term]: [entry(term, [pos], term)] }, source)
    assert.equal(match.term, term)
    assert.equal(match.span, source)
  }
})

test('a legacy fallback glyph remains usable without the retired star', () => {
  const rank = prediction('人', [['人ひと0', 0.95], ['人じん0', 0.05]], 2)
  const tap = { text: '人', charOffset: 1, paraText: '革人', senseRanking: rank }
  const tokens = [{ start: 0, end: 2, surface_form: '革人', basic_form: '*' }]
  const result = lookupTap(dict, null, tap, tokens)
  assert.equal(result[0].offset, 1)
  assert.equal(first(result).contextualSenseId, undefined)
  assert.equal(result[0].span, '人')
})

test('a fully contextual lookup keeps やがった ahead of the isolated particle', () => {
  const words = {
    や: [entry('や', ['prt'], 'や')],
    やがる: [entry('やがる', ['aux-v', 'v5r'], 'やがる')],
  }
  const [first] = lookupTap(words, tokenizer, { text: 'や', charOffset: 0, paraText: 'やがったんだ' })
  assert.equal(first.span, 'やがった')
})
