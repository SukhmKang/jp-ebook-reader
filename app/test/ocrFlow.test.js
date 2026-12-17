import test from 'node:test'
import assert from 'node:assert/strict'
import { linkColumns } from '../src/utils/ocrFlow.js'
import { readingParagraphs } from '../src/utils/ocrTap.js'
import { parseOcrJson } from '../src/utils/r2.js'
import { occurrences } from '../scripts/build_rerank_requests.js'

function word(text, x, y) {
  return { text, bounding_box: { x, y, w: 76, h: 70 } }
}
function paragraph(...words) {
  return { words, text: words.map(w => w.text).join('') }
}

// Four full-height columns in a single unbroken OCR paragraph, plus a
// differently indented column that should not distort the normal margins.
const reference = paragraph(
  word('本', 2000, 3370), word('を', 1860, 140),
  word('読', 1860, 3372), word('み', 1720, 142),
  word('な', 1720, 3371), word('が', 1580, 141),
  word('ら', 1580, 3370), word('話', 1440, 300),
)
function page(...paragraphs) {
  return { height: 3592, blocks: [{ paragraphs: [reference] }, { paragraphs }] }
}

test('links neighboring OCR paragraphs across aligned RTL columns on a prose page', () => {
  for (const [end, start] of [['思', 'う'], ['読', 'んで'], ['招', '待']]) {
    const before = paragraph(word(end, 1000, 3371))
    const after = paragraph(word(start, 860, 140))
    const links = linkColumns(page(before, after))
    assert.equal(links.size, 1)
    assert.equal(links.get(before), after)
  }
})

test('keeps successive continuations in reading order and leaves the OCR intact', () => {
  const first = paragraph(word('彼', 1000, 3371))
  const middle = paragraph(word('と', 860, 142), word('し', 860, 3368))
  const last = paragraph(word('て', 720, 145))
  const original = page(first, middle, last)
  const snapshot = structuredClone(original)
  const links = linkColumns(original)
  assert.equal(links.get(first), middle)
  assert.equal(links.get(middle), last)
  assert.equal(links.has(last), false)
  assert.deepEqual(original, snapshot)
})

test('does not join punctuation, new indentation, missing columns or wrong direction', () => {
  const before = paragraph(word('思', 1000, 3371))
  const after = paragraph(word('う', 860, 140))
  for (const target of [
    paragraph(word('「', 860, 140)),
    paragraph(word('う', 860, 220)),
    paragraph(word('う', 720, 140)),
    paragraph(word('う', 1140, 140)),
    { text: 'う' },
  ]) {
    assert.equal(linkColumns(page(before, target)).size, 0)
  }
  assert.equal(linkColumns(page(paragraph(word('。', 1000, 3371)), after)).size, 0)
  assert.equal(linkColumns(page(paragraph(word('思', 1000, 3240)), after)).size, 0)
})

test('never links separate OCR blocks or infers a layout from isolated speech bubbles', () => {
  const before = paragraph(word('思', 1000, 3371))
  const after = paragraph(word('う', 860, 140))
  const split = page(before)
  split.blocks.push({ paragraphs: [after] })
  assert.equal(linkColumns(split).size, 0)
  assert.equal(linkColumns({ height: 3592, blocks: [{ paragraphs: [before, after] }] }).size, 0)
  assert.equal(linkColumns(null).size, 0)
})

test('manga blocks keep their own context, without establishing or joining prose wraps', () => {
  const before = paragraph(word('一', 1000, 3371))
  const after = paragraph(word('人', 860, 140))
  after.ruby = [{ start: 0, end: 1, base: '人', text: 'ひと', confidence: 0.98,
    bounding_box: { x: 940, y: 140, w: 30, h: 70 } }]
  const input = { ...page(before, after), width: 2200, full_text: reference.text + '一人' }
  const prose = readingParagraphs(input)
  assert.equal(prose[1].text, '一人')
  assert.equal(prose[1].ruby[0].start, 1)
  input.blocks[0].manga = true
  assert.equal(linkColumns(input).size, 0)
  delete input.blocks[0].manga
  input.blocks[1].manga = true
  const raw = { filename: 'sample', pages: [input] }
  const [imported] = parseOcrJson('sample', raw).pages
  assert.equal(linkColumns(imported).size, 0)
  const rows = readingParagraphs(imported)
  assert.deepEqual(rows.map(r => r.text), [reference.text, '一', '人'])
  assert.equal(rows[2].ruby[0].start, 0)

  const entry = { headword: '人', readings: ['ひと'], senses: [1, 2].map(i => ({ id: 'n' + i, glosses: ['person'] })) }
  const dict = { __meta__: { sourceSha256: 'sha' }, 人: [entry], 一人: [entry] }
  const requests = [...occurrences(raw, dict, null)]
  assert.equal(requests.length, 1)
  assert.equal(requests[0].target, '人')
  assert.equal(requests[0].context, '一人')
  assert.equal(requests[0].reading, 'ひと')
  assert.equal(requests[0].paragraphIndex, 1)
})
