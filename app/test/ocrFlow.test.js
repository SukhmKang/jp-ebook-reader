import test from 'node:test'
import assert from 'node:assert/strict'
import { linkColumns } from '../src/utils/ocrFlow.js'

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
