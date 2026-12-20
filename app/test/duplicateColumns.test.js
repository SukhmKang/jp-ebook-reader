import assert from 'node:assert/strict'
import test from 'node:test'
import { occurrences } from '../scripts/build_rerank_requests.js'
import { createExplanationSelector } from '../src/utils/explanationPassage.js'
import { hitTest, lookupParagraphs, pageTargets, readingParagraphs } from '../src/utils/ocrTap.js'
import { lookupTap } from '../src/utils/readerLookup.js'
import { LOOKUP_VERSION } from '../src/utils/senseSelection.js'

function column(x, text, y = 50) {
  const words = Array.from(text, (t, i) => ({
    text: t, bounding_box: { x, y: y + i * 50, w: 40, h: 48 },
  }))
  return { text, words }
}

function page(...paragraphs) {
  return { width: 450, height: 1200, blocks: paragraphs.map(p => ({ paragraphs: [p] })) }
}

const tokenizer = {
  tokenize: text => text.match(/椅子|./gu).map(surface_form => ({ surface_form, basic_form: surface_form, pos: '名詞' })),
}
const dict = {
  __meta__: { sourceSha256: 'test' },
  椅子: [{ headword: '椅子', pos: ['n'] }],
  目: [{ headword: '目', pos: ['n'], senses: ['eye', 'point'].map(id => ({ id, glosses: [id] })) }],
}

test('a wrap into a partial duplicate follows the complete printed column from either side', () => {
  const first = column(270, 'あ。'.repeat(9) + 'そこに椅')
  const fragment = column(201, '子に座る。')
  const full = column(200, '子に座る。目を閉じる。')
  // The complete OCR pass grouped two kana in one box.
  full.words.splice(2, 2, { text: '座る', bounding_box: { x: 200, y: 150, w: 40, h: 98 } })
  const input = page(column(340, '別の文があった。'), first, fragment, full)
  const original = structuredClone(input)
  const targets = pageTargets(input)
  assert.equal(readingParagraphs(input).length, 4)
  assert.equal(targets.length, original.blocks.flatMap(b => b.paragraphs[0].words).length - fragment.words.length)
  for (const [x, y] of [[290, 1124], [221, 74]]) {
    const tap = hitTest(targets, x, y, 0.3, 0.3)
    assert.equal(tap.paraText, first.text + full.text)
    const [best] = lookupTap(dict, tokenizer, tap)
    assert.equal(best.span, '椅子')
    const explanation = createExplanationSelector([input], 0, tap)(best.offset, best.span)
    assert.equal(explanation.paraText, 'そこに椅子に座る。')
    assert.equal(explanation.focus.text, '椅子')
  }
  assert.deepEqual(input, original)
})

test('a repeated tail at a column break is removed only from the reading view', () => {
  const first = column(270, '目を開く。', 900)
  const tail = column(200, '雨が降る。', 300)
  const full = column(200, '風が吹く。雨が降る。')
  const raw = { text: first.text + tail.text, words: [...first.words, ...tail.words] }
  const input = page(raw, full)
  const [request] = [...occurrences({ pages: [input] }, dict, tokenizer)]
  raw.words[0].sense_ranking = {
    key: request.key, target: '目', id: 'point', score: 0.98, second: 0.02, lookupVersion: LOOKUP_VERSION,
  }
  assert.deepEqual(lookupParagraphs(input).map(r => r.text), [first.text, full.text])
  assert.deepEqual(readingParagraphs(input).map(r => r.text), [raw.text, full.text])
  const tap = hitTest(pageTargets(input), 290, 925, 1, 1)
  const [best] = lookupTap(dict, tokenizer, tap)
  assert.equal(best.groups[0].entries[0].contextualSenseId, 'point')
})

test('preserve repeated speech, nearby text, conflicting scans, unique ruby and manga', () => {
  const full = column(200, '君に会いたい。')
  const fragment = column(200, '君に会い')
  const shifted = structuredClone(fragment)
  shifted.words[2].bounding_box.x += 40
  const stale = structuredClone(fragment)
  stale.words[2].text = '違'
  const ruby = structuredClone(fragment)
  ruby.ruby = [{ start: 0, end: 1, base: '君', text: 'きみ', confidence: 0.99,
    bounding_box: { x: 242, y: 50, w: 14, h: 45 } }]
  const manga = page(full, fragment)
  manga.blocks[0].manga = true
  for (const input of [
    page(full, column(130, full.text)), page(full, column(200, fragment.text, 250)),
    page(full, shifted), page(full, stale), page(full, column(200, '僕に会い')), page(full, ruby), manga,
  ]) {
    assert.deepEqual(lookupParagraphs(input), readingParagraphs(input))
  }
  assert.deepEqual(lookupParagraphs(page(full, fragment)).map(r => r.text), [full.text])
})
