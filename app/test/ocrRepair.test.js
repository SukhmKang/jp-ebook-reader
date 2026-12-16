import assert from 'node:assert/strict'
import test from 'node:test'
import { missingPage, readRepair } from '../src/utils/ocrRepair.js'

const word = { text: '森', bounding_box: { x: 4, y: 4, w: 12, h: 12 } }
const page = {
  page_index: 1, width: 20, height: 20, full_text: '森',
  blocks: [{ paragraphs: [{ text: '森', words: [word] }] }],
}
const repair = { filename: 'sample', pages: [null, page] }

test('only empty, visible pages offer the local OCR recovery action', () => {
  const pages = [page, { width: 0, height: 0, full_text: '', blocks: [] }]
  assert.equal(missingPage(null, 0, 0), null)
  assert.equal(missingPage(pages, 0, 0), null)
  assert.equal(missingPage(pages, 0, 1), 1)
  assert.equal(missingPage([null], 0, 0), 0)
})

test('a repair must match the book, edition, page and usable OCR structure', () => {
  assert.equal(readRepair(repair, 'sample', 2, 1), page)
  assert.throws(() => readRepair(repair, 'wrong', 2, 1))
  assert.throws(() => readRepair(repair, 'sample', 3, 1))
  assert.throws(() => readRepair(repair, 'sample', 2, 0))
  for (const bad of [{ page_index: 3 }, { width: 0 }, { blocks: [] }]) {
    assert.throws(() => readRepair({ ...repair, pages: [null, { ...page, ...bad }] }, 'sample', 2, 1))
  }
})
