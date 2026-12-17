import test from 'node:test'
import assert from 'node:assert/strict'
import { occurrences } from '../scripts/build_rerank_requests.js'
import { readingParagraphs } from '../src/utils/ocrTap.js'
import { lookupTap } from '../src/utils/readerLookup.js'
import { parseOcrJson } from '../src/utils/r2.js'
import { passageAt, LOOKUP_VERSION, SENSE_MODEL } from '../src/utils/senseSelection.js'

const dict = {
  __meta__: { sourceSha256: 'abc' },
  terms: { '9月': ['9'], 目: ['1'] },
  entries: Object.fromEntries([['9', '9月'], ['1', '目']].map(([id, headword]) => [id, {
    id, headword, pos: ['n'],
    senses: ['first', 'second'].map((s, i) => ({ id: id + ':' + i, glosses: [s], pos: ['n'] })),
  }])),
}

function word(text) {
  return { text, bounding_box: { x: 10, y: 10, w: 5, h: 10 } }
}
function fixture() {
  const text = '𠮷目9月目'
  return {
    filename: 'book',
    pages: [{ width: 60, height: 100, full_text: text,
      blocks: [{ paragraphs: [{ text, words: [word(text)] }] }] }],
  }
}
const tokenizer = {
  tokenize: () => ['𠮷', '目', '9月', '目'].map(s => ({ surface_form: s, basic_form: s, pos: '名詞' })),
}

test('shared builder addresses mixed-script, repeated and in-box taps using Unicode offsets', () => {
  const book = fixture()
  const rows = [...occurrences(book, dict, tokenizer)]
  assert.deepEqual(rows.map(r => [r.target, r.wordOffset, r.charOffset]),
    [['目', 2, 1], ['9月', 3, 2], ['目', 5, 4]])
  assert.notEqual(rows[0].key, rows[2].key)
  const w = book.pages[0].blocks[0].paragraphs[0].words[0]
  book.sense_reranker = { model: SENSE_MODEL, lookupVersion: LOOKUP_VERSION,
    dictionarySha256: 'abc', revision: 1, occurrenceCount: 3 }
  w.sense_rankings = Object.fromEntries(rows.map((r, i) => [r.wordOffset, {
    key: r.key, lookupVersion: LOOKUP_VERSION, target: r.target, id: r.candidates[i % 2].id,
    score: 0.9, second: 0.09,
  }]))
  const imported = parseOcrJson('book', book)
  const [{ words, text }] = readingParagraphs(imported.pages[0])
  for (const row of rows) {
    const tap = { words, paraText: text, text, hitOffset: row.wordOffset, charOffset: 0 }
    const [selected] = lookupTap(dict, tokenizer, tap)
    assert.equal(selected.groups[0].entries[0].contextualSenseId, w.sense_rankings[row.wordOffset].id)
    assert.equal(lookupTap(dict, tokenizer, { ...tap, manual: true })[0].ranking, null)
    assert.equal(lookupTap(dict, tokenizer, { ...tap, paraText: text + '違' })[0].ranking, null)
  }
})

test('limited extra passage includes adjacent dialogue and never a different block', () => {
  const para = text => ({ text, words: [word(text)] })
  const rows = readingParagraphs({ height: 100, blocks: [
    { paragraphs: [para('他')] },
    { paragraphs: [para('前'.repeat(200)), para('𠮷目'), para('次'.repeat(200))] },
  ] })
  const { text, words } = rows[2]
  const ctx = passageAt(text, 2, words)
  assert.equal(ctx.charOffset, 129)
  assert.equal(ctx.context, '前'.repeat(128) + text + '次'.repeat(126))
  assert.equal(passageAt('他', 0, rows[0].words).context, '他')
  const long = '𠮷'.repeat(95) + '山'.repeat(32) + '他'.repeat(600)
  const segment = passageAt(long, 190)
  assert.equal(Array.from(segment.context).slice(segment.charOffset, segment.charOffset + 32).join(''), '山'.repeat(32))
})

test('a corrupt tap box cannot displace saved offline text', () => {
  const book = fixture()
  const w = book.pages[0].blocks[0].paragraphs[0].words[0]
  w.bounding_box.x = 500
  assert.throws(() => parseOcrJson('book', book), /tap location/)
  delete w.bounding_box
  assert.throws(() => parseOcrJson('book', book), /tap location/)
})

test('an update with missing Jev data cannot displace an offline copy', () => {
  const book = fixture()
  book.sense_reranker = { model: SENSE_MODEL, lookupVersion: LOOKUP_VERSION,
    dictionarySha256: 'abc', revision: 1, occurrenceCount: 1 }
  assert.throws(() => parseOcrJson('book', book), /Incomplete Jev/)
  book.sense_reranker.revision = 0
  assert.throws(() => parseOcrJson('book', book), /Invalid Jev/)
})
