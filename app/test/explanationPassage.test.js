import assert from 'node:assert/strict'
import test from 'node:test'
import { createExplanationSelector } from '../src/utils/explanationPassage.js'
import { readingParagraphs } from '../src/utils/ocrTap.js'

const word = (text, x = 400, y = 50, h = 900, w = 25) =>
  ({ text, bounding_box: { x, y, w, h } })
const para = (...words) => ({ text: words.map(w => w.text).join(''), words })
const page = (...rows) => ({
  width: 800, height: 1000, blocks: rows.map(row => ({
    paragraphs: [typeof row === 'string' ? para(word(row)) : row],
  })),
})

function selector(pages, index, row = 0) {
  const selection = readingParagraphs(pages[index])[row]
  return createExplanationSelector(pages, index, { ...selection, paraText: selection.text })
}

test('both sides of a mid-word page break receive one sentence without running titles or future text', () => {
  const pages = [
    page('朝が来た。', '二人は駅まで歩い'),
    page(para(word('12小説の題', 15, 10, 16)), 'た。秘密がある。'),
    page('翌日の話。'),
  ]
  const left = selector(pages, 0, 1)(6, '歩い')
  const right = selector(pages, 1, 1)(0, 'た')
  assert.equal(left.paraText, '二人は駅まで歩いた。')
  assert.equal(right.paraText, left.paraText)
  assert.equal(right.storyContext, '朝が来た。')
  assert.equal(left.storyContext, right.storyContext)
  assert.deepEqual(right.focus, { start: 8, end: 9, text: 'た' })
  assert.equal(right.followingContext, undefined)
})

test('inline margin numeral is removed without moving dictionary boxes, ruby or later occurrences', () => {
  const paragraph = para(word('2', 400, 10, 18), word('明日。明日だ。'))
  paragraph.ruby = [{ base: '明日', start: 1, end: 3, text: 'あした', confidence: 1,
    bounding_box: { x: 435, y: 60, h: 36, w: 12 } }]
  const pages = [page('待つのは'), page(paragraph)]
  const get = selector(pages, 1)
  const result = get(1, '明')
  assert.equal(result.paraText, '待つのは明日。')
  assert.deepEqual(result.focus.readings, [{ base: '明日', text: 'あした', start: 4, end: 6 }])
  assert.equal(result.focus.start, 4)
  assert.equal(get(4, '明日').paraText, '明日だ。')
  assert.equal(get(4, '明日').focus.start, 0)
  assert.equal(get(0, '2'), null)
  assert.equal(paragraph.text, '2明日。明日だ。')
  assert.equal(paragraph.ruby[0].start, 1)
})

test('identical spellings in repeated paragraphs and astral characters keep their exact address', () => {
  const pages = [page('𠮷野があれとあれを見た。', '𠮷野があれとあれを見た。')]
  const get = selector(pages, 0, 1)
  const result = get(7, 'あれ')
  assert.equal(result.storyContext, '𠮷野があれとあれを見た。')
  assert.equal(result.paraText.slice(result.focus.start, result.focus.end), 'あれ')
  assert.equal(result.focus.start, 7)
  assert.equal(get(4, 'あれ').focus.start, 4)
  assert.equal(get(4, 'それ'), null)
})

test('retains dialogue attribution across page breaks and separates adjacent speakers', () => {
  const pages = [page('彼は急いだ。「誰？」'), page('と彼女は聞いた。「君だよ」「本当？」')]
  const first = selector(pages, 0)(7, '誰')
  assert.equal(first.paraText, '「誰？」と彼女は聞いた。')
  assert.equal(first.storyContext, '彼は急いだ。')
  assert.equal(selector(pages, 1)(1, '彼女').paraText, first.paraText)
  assert.equal(selector(pages, 1)(9, '君').paraText, '「君だよ」')
})

test('only a short immediate speaker attribution may follow a quote', () => {
  const get = selector([page('「どこ？」', '彼女が聞いた。答えは秘密だ。', '「大阪」')], 0)
  const result = get(1, 'どこ')
  assert.equal(result.paraText, '「どこ？」')
  assert.equal(result.followingContext, '彼女が聞いた。')
  assert.equal(result.storyContext, '')
})

test('do not join across missing pages, titles, new dialogue or a paragraph ending high on the page', () => {
  for (const pages of [
    [page('もう'), null, page('帰った。')],
    [page('もう'), page('第三章', '帰った。')],
    [page('もう'), page('「帰った。」')],
    [page(para(word('もう', 100, 50, 200))), page('帰った。')],
  ]) assert.equal(selector(pages, 0)(0, 'もう').paraText, 'もう')
  const pages = [page('2月25日は雨で、食べて'), page('もすぐ戻した。')]
  assert.equal(selector(pages, 1)(0, 'も').paraText, '2月25日は雨で、食べてもすぐ戻した。')
})

test('a manga selection is one entire bubble, with earlier bubbles in story order only', () => {
  const bubble = (...lines) => ({ manga: true, paragraphs: lines.map(line => para(word(line))) })
  const pages = [page('前のページ'), { width: 800, height: 1000, blocks: [
    bubble('ねえ'), bubble('何？', '待って。'), bubble('後の台詞'),
  ] }]
  const first = selector(pages, 1, 1)(0, '何')
  const second = selector(pages, 1, 2)(0, '待って')
  assert.equal(first.paraText, '何？\n待って。')
  assert.equal(second.paraText, first.paraText)
  assert.equal(second.focus.start, 3)
  assert.equal(second.storyContext, '前のページ\nねえ')
})

test('caps the preceding story at 3,000 code points with no broken surrogate pairs', () => {
  const pages = [page('昔'.repeat(100) + '𠮷' + '前'.repeat(2998) + '。今だ。後だ。')]
  const result = selector(pages, 0)(3101, '今')
  assert.equal(result.storyContext, '𠮷' + '前'.repeat(2998) + '。')
  assert.equal(result.paraText, '今だ。')
})

test('an out-of-order vertical dialogue column is placed after the preceding column without changing the tap', () => {
  const column = (x, text) => para(...Array.from(text, (c, i) => word(c, x, 50 + i * 26, 25)))
  const pages = [page(column(300, '「どこに行くの？」'), column(360, '二人は駅前で立ち止まった。'),
    column(240, '「まだ分からない。」'))]
  const result = selector(pages, 0)(1, 'どこ')
  assert.equal(result.storyContext, '二人は駅前で立ち止まった。')
  assert.equal(result.paraText, '「どこに行くの？」')
  assert.match(readingParagraphs(pages[0])[0].text, /^「どこ/)
})
