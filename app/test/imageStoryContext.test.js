import assert from 'node:assert/strict'
import test from 'node:test'
import { imageStoryContext } from '../src/utils/imageStoryContext.js'

function bubble(text, x) {
  return { manga: true, paragraphs: [{ text, words: [{ bounding_box: { x, y: 50, w: 10, h: 50 } }] }] }
}
function page(...blocks) {
  return { width: 100, height: 200, blocks, full_text: 'Do not fall back to this on the selected page' }
}
const pages = [
  page(bubble('前', 20)),
  page(bubble('甲', 80), bubble('乙', 50), bubble('丙', 10)),
  page(bubble('次', 80), bubble('最後', 20)),
]
const right = { offset: 0, x: 0.5, y: 0.25, width: 0.2, height: 0.25 }
const left = { offset: 1, x: 0.75, y: 0.25, width: 0.25, height: 0.25 }

test('right-page crop stops before the first selected bubble even on a spread', () => {
  const expected = '[Page 1]\n前\n\n[Page 2]\n甲'
  assert.equal(imageStoryContext(pages, 1, [right]), expected)
  assert.equal(imageStoryContext(pages, 1, [{ ...right, x: 0, width: 0.55 }, left]), expected)
})

test('the first bubble on the left has only the previous pages as context', () => {
  const expected = '[Page 1]\n前\n\n[Page 2]\n甲\n乙\n丙'
  assert.equal(imageStoryContext(pages, 1, [left]), expected)
  assert.equal(imageStoryContext(pages, 1, [{ ...right, x: 0, width: 0.05 }, left]), expected)
  assert.equal(imageStoryContext(pages, 2, [{ ...left, offset: 0 }]), expected)
})

test('a crop of only ruby excludes the entire selected bubble and every later bubble', () => {
  const selected = bubble('一', 40)
  const paragraph = bubble('二', 20).paragraphs[0]
  paragraph.ruby = [{ bounding_box: { x: 55, y: 60, w: 5, h: 10 } }]
  selected.paragraphs.push(paragraph)
  const sheet = page(bubble('前', 80), selected, bubble('後', 10))
  assert.equal(imageStoryContext([sheet], 0, [right]), '[Page 1]\n前')
  assert.equal(imageStoryContext([{ ...sheet, blocks: [{ ...selected, manga: false }] }], 0, [right]),
    '[Page 1]\n一')
})

test('missing OCR or no intersecting text never discloses the rest of a page', () => {
  assert.equal(imageStoryContext(null, 1, [right]), '')
  assert.equal(imageStoryContext(pages, 1, []), '')
  assert.equal(imageStoryContext(pages, 0, [right]), '')
  assert.equal(imageStoryContext([pages[0], null], 1, [right]), '[Page 1]\n前')
  assert.equal(imageStoryContext(pages, 1, [{ ...right, y: 0.5 }]), '[Page 1]\n前')
})

test('crop context remains capped and includes the most recent earlier dialogue', () => {
  const story = imageStoryContext([page(bubble('前'.repeat(15000), 0)), pages[1]], 1, [right])
  assert.ok(story.length <= 12000)
  assert.ok(story.endsWith('[Page 2]\n甲'))
})
