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
const empty = { storyContext: '', precedingContext: '', followingContext: '' }

test('a right-page crop has separate nearby dialogue in bubble order, including the facing page', () => {
  assert.deepEqual(imageStoryContext(pages, 1, [right]), {
    storyContext: '', precedingContext: '前\n甲', followingContext: '丙\n次\n最後',
  })
  assert.deepEqual(imageStoryContext(pages, 1, [{ ...right, x: 0, width: 0.55 }, left]), {
    storyContext: '', precedingContext: '前\n甲', followingContext: '最後',
  })
})

test('a left-page crop keeps the same neighbors in portrait and landscape', () => {
  const expected = { storyContext: '', precedingContext: '前\n甲\n乙\n丙', followingContext: '最後' }
  assert.deepEqual(imageStoryContext(pages, 1, [left]), expected)
  assert.deepEqual(imageStoryContext(pages, 1, [{ ...right, x: 0, width: 0.05 }, left]), expected)
  assert.deepEqual(imageStoryContext(pages, 2, [{ ...left, offset: 0 }]), expected)
})

test('a crop excludes every bubble between its first and last matches in reading order', () => {
  const sheet = page(bubble('前', 90), bubble('一', 50), bubble('途中', 0), bubble('二', 60),
    bubble('後', 40), bubble('次', 30), bubble('最後', 20), bubble('先', 10))
  assert.deepEqual(imageStoryContext([sheet], 0, [right]), {
    storyContext: '', precedingContext: '前', followingContext: '後\n次\n最後\n先',
  })
})

test('short interjections retain the answer across pages, within six bubbles on either side', () => {
  const short = ['え', 'あ', 'うん']
  const opening = page(...['遠', '一', '二', '三', ...short].map(t => bubble(t, 80)))
  const sheet = page(bubble('選択', 50), ...short.map(t => bubble(t, 20)))
  const reply = page(bubble('そうだ', 50))
  const ending = page(bubble('わかった', 20), bubble('答え', 10), bubble('先', 0))
  assert.deepEqual(imageStoryContext([opening, sheet, reply, ending], 1, [right]), {
    storyContext: '遠', precedingContext: '一\n二\n三\nえ\nあ\nうん',
    followingContext: 'え\nあ\nうん\nそうだ\nわかった\n答え',
  })
})

test('long dialogue stops at three bubbles and short prose never expands', () => {
  const long = '話'.repeat(28)
  const dialogue = page(bubble('選択', 50), bubble(long, 40), bubble('続き', 30),
    bubble('返事', 20), bubble('先', 10))
  assert.equal(imageStoryContext([dialogue], 0, [right]).followingContext, long + '\n続き\n返事')
  const prose = page({ paragraphs: dialogue.blocks.map((b, i) =>
    i === 1 ? bubble('短', 40).paragraphs[0] : b.paragraphs[0]) })
  assert.equal(imageStoryContext([prose], 0, [right]).followingContext, '短\n続き\n返事')
})

test('a crop of only ruby excludes its whole bubble, including the other columns', () => {
  const selected = bubble('一', 40)
  const paragraph = bubble('二', 20).paragraphs[0]
  paragraph.ruby = [{ bounding_box: { x: 55, y: 60, w: 5, h: 10 } }]
  selected.paragraphs.push(paragraph)
  const sheet = page(bubble('前', 80), selected, bubble('後', 10))
  assert.deepEqual(imageStoryContext([sheet], 0, [right]), {
    storyContext: '', precedingContext: '前', followingContext: '後',
  })
  assert.deepEqual(imageStoryContext([page({ ...selected, manga: false }), pages[1]], 0, [right]),
    { ...empty, precedingContext: '一' })
})

test('no OCR anchor permits only older history, never the selected page, spread or future', () => {
  assert.deepEqual(imageStoryContext(null, 1, [right]), empty)
  assert.deepEqual(imageStoryContext(pages, 1, []), empty)
  assert.deepEqual(imageStoryContext(pages, 0, [right]), empty)
  const older = { ...empty, storyContext: '前' }
  assert.deepEqual(imageStoryContext([pages[0], null], 1, [right]), older)
  assert.deepEqual(imageStoryContext(pages, 1, [{ ...right, y: 0.5 }]), older)
  assert.deepEqual(imageStoryContext(pages, 1, [{ ...right, y: 0.5 }, { ...left, y: 0.5 }]), older)
  assert.deepEqual(imageStoryContext(pages, 1, [right, { ...left, y: 0.5 }]),
    { ...empty, precedingContext: '前\n甲' })
})

test('nearby bubbles can cross sparse pages but never a blank, missing OCR or a change of format', () => {
  const selected = page(bubble('選択', 50))
  assert.deepEqual(imageStoryContext([selected, pages[0], pages[2]], 0, [right]), {
    ...empty, followingContext: '前\n次\n最後',
  })
  for (const gap of [null, page(), page({ ...bubble('題', 10), manga: false })]) {
    assert.deepEqual(imageStoryContext([selected, gap, pages[2]], 0, [right]), empty)
  }
  assert.deepEqual(imageStoryContext([pages[1], null, selected], 2, [right]), empty)
})

test('caps prioritize closest dialogue without splitting supplementary characters or repeating history', () => {
  const prev = '遠'.repeat(4000) + '近'.repeat(2099) + '𠮷'
  const sheet = page(bubble(prev, 80), bubble('直'.repeat(900), 70), bubble('選択', 50),
    bubble('𠮷'.repeat(850), 40))
  assert.deepEqual(imageStoryContext([sheet], 0, [right]), {
    storyContext: '近'.repeat(2098) + '𠮷', precedingContext: '直'.repeat(900),
    followingContext: '𠮷'.repeat(800),
  })
  const background = imageStoryContext([page(bubble('𠮷'.repeat(4200), 20)), page()], 1, [right])
  assert.deepEqual(background, { ...empty, storyContext: '𠮷'.repeat(3000) })
})
