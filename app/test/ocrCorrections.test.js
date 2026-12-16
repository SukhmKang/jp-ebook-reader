import test from 'node:test'
import assert from 'node:assert/strict'
import { applyOcrCorrections } from '../src/utils/ocrCorrections.js'

function word(text, y, x = 100) {
  return {
    text,
    bounding_box: { x, y, w: 20, h: 20 * text.length },
    sense_ranking: { target: text },
  }
}

function page(words, fullText) {
  const text = words.map((w) => w.text).join('')
  return { full_text: fullText ?? text, blocks: [{ text, paragraphs: [{ text, words }] }] }
}

function correct(number, source, bookId = 'norwegian_wood') {
  const pages = Array(number).fill(null)
  pages[number - 1] = source
  return applyOcrCorrections(bookId, pages)[number - 1]
}

function checkText(result, expected) {
  const block = result.blocks[0]
  const para = block.paragraphs[0]
  assert.equal(block.text, expected)
  assert.equal(para.text, expected)
  assert.equal(para.words.map((w) => w.text).join(''), expected)
  assert.equal(result.full_text.replace(/\s/g, ''), expected)
}

test('Norwegian Wood p30 keeps the shoe and corrects the bag without changing the cached source', () => {
  const source = page([word('靴', 0), word('も', 20), word('靴', 40), word('も', 60)], '靴も\n 靴も')
  const snapshot = structuredClone(source)
  const result = correct(30, source)
  checkText(result, '靴も鞄も')
  assert.equal(result.full_text, '靴も\n 鞄も')
  const words = result.blocks[0].paragraphs[0].words
  assert.equal(words[0], source.blocks[0].paragraphs[0].words[0])
  assert.deepEqual(words[2].bounding_box, { x: 100, y: 40, w: 20, h: 20 })
  assert.equal(words[2].sense_ranking, null)
  assert.deepEqual(source, snapshot)
  assert.equal(correct(30, result), result)
  assert.equal(correct(30, source, 'another_book'), source)
  assert.equal(correct(31, source), source)
})

test('confirmed misreads also work inside compounds and across boxes', () => {
  const source = page([word('大きな', 0), word('革靴', 60), word('が置いて', 100)])
  checkText(correct(398, source), '大きな革鞄が置いて')
  checkText(correct(400, page([word('着いて靴をよっこら', 0)])), '着いて鞄をよっこら')
  checkText(correct(16, page([word('ひどく', 0), word('い', 60), word('心と', 80)])), 'ひどくしんと')
  checkText(correct(216, page([word('誰も覚めてくれ', 0)])), '誰も賞めてくれ')
  checkText(correct(172, page([word('しかし、たくさんしかが', 0)])), 'しかし、たくさんしわが')
  const unrelated = page([word('革靴を買う', 0)])
  assert.equal(correct(398, unrelated), unrelated)
})

test('clears a stale ranking that reaches from the preceding box into a corrected character', () => {
  const leather = word('革', 60)
  leather.sense_ranking.target = '革靴'
  const source = page([word('大きな', 0), leather, word('靴', 80), word('が置いて', 100)])
  const result = correct(398, source)
  checkText(result, '大きな革鞄が置いて')
  const words = result.blocks[0].paragraphs[0].words
  assert.equal(words[0].sense_ranking.target, '大きな')
  assert.equal(words[1].sense_ranking, null)
  assert.equal(words[2].sense_ranking, null)
  assert.equal(leather.sense_ranking.target, '革靴')
})

test('remove only a second scan of the same vertical text, even with different segmentation', () => {
  const words = [
    word('ここ', 0), word('です', 40), word('か', 80), word('?', 100),
    word('ですか', 41, 101), word('?', 101, 101), word('つまり', 125),
  ]
  const source = page(words, 'ここですか?\nですか? つまり')
  const result = correct(1, source, 'another_book')
  checkText(result, 'ここですか?つまり')
  assert.equal(result.full_text, 'ここですか? つまり')
  assert.equal(result.blocks[0].paragraphs[0].words.at(-1), words.at(-1))
  assert.equal(correct(1, result), result)
})

test('keep a sentence ending that fills a gap above an identical ending', () => {
  const source = page([
    word('な', 0), word('次に', 80), word('な', 120), word('った', 140), word('。', 180),
    word('った', 20), word('。', 60),
  ])
  assert.equal(correct(390, source, 'butter'), source)
})

test('preserve deliberate repetition, insufficient geometry and mismatched page text', () => {
  const original = [word('そう', 0), word('だ', 40)]
  for (const repeated of [
    [word('そう', 60), word('だ', 100)],
    [word('そう', 0, 60), word('だ', 40, 60)],
    [word('そう', 0), word('ね', 40)],
    [{ text: 'そう' }, { text: 'だ' }],
  ]) {
    const source = page([...original, ...repeated])
    assert.equal(correct(1, source), source)
  }
  const inconsistent = page([...original, ...original], '別の文章')
  assert.equal(correct(1, inconsistent), inconsistent)
  assert.equal(applyOcrCorrections('norwegian_wood', null), null)
  assert.deepEqual(applyOcrCorrections('norwegian_wood', [null]), [null])
})
