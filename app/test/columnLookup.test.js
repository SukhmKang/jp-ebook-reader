import test from 'node:test'
import assert from 'node:assert/strict'
import { fileURLToPath } from 'node:url'
import kuromoji from 'kuromoji'
import { occurrences } from '../scripts/build_rerank_requests.js'
import { hitTest, pageTargets, lookupParagraphs, readingParagraphs } from '../src/utils/ocrTap.js'
import { lookupTap } from '../src/utils/readerLookup.js'
import { createExplanationSelector } from '../src/utils/explanationPassage.js'
import { LOOKUP_VERSION } from '../src/utils/senseSelection.js'

const tokenizer = await new Promise((resolve, reject) => {
  const dicPath = fileURLToPath(new URL('../public/kuromoji', import.meta.url))
  kuromoji.builder({ dicPath }).build((error, t) => error ? reject(error) : resolve(t))
})

function noun(headword, reading) {
  return [{ id: headword, headword, pos: ['n'], readings: [reading],
    senses: [1, 2].map(i => ({ id: headword + i, pos: ['n'], glosses: ['sense ' + i] })) }]
}

const dict = {
  __meta__: { sourceSha256: 'sha' },
  椅子: noun('椅子', 'いす'), 子: noun('子', 'こ'), 目: noun('目', 'め'),
  趣味: noun('趣味', 'しゅみ'), 味: noun('味', 'あじ'),
}

// Full columns with 22 character cells. No OCR paragraph contains a wrap.
function column(x, text) {
  const words = Array.from(text, (ch, i) => ({
    text: ch, bounding_box: { x, y: 50 + i * 50, w: 40, h: 48 },
  }))
  return { text, words }
}

function page(last = '椅', next = '子に座る。目を閉じる。') {
  const left = ('𠮷。' + 'あ。'.repeat(8) + 'そこに').slice(0, 23 - last.length)
  return { width: 460, height: 1200, blocks: [
    { paragraphs: [column(340, '今日は天気がいい。'), column(270, left + last)] },
    { paragraphs: [column(200, next), column(130, '話が始まった。')] },
  ] }
}

function tap(page, box) {
  return hitTest(pageTargets(page), box.x + box.w / 2, box.y + box.h / 2, 0.5, 0.5)
}

test('either side of a split word selects the same spelling, offsets and explanation', () => {
  for (const sameBlock of [false, true]) {
    const input = page()
    if (sameBlock) input.blocks[0].paragraphs.push(...input.blocks.pop().paragraphs)
    const original = structuredClone(input)
    assert.equal(readingParagraphs(input).length, 4)
    const [a, b] = input.blocks.flatMap(block => block.paragraphs).slice(1, 3)
    for (const word of [a.words.at(-1), b.words[0]]) {
      const target = tap(input, word.bounding_box)
      const [match] = lookupTap(dict, tokenizer, target)
      assert.equal(match.span, '椅子')
      assert.equal(match.offset, a.text.length - 1)
      const explanation = createExplanationSelector([input], 0, target)(match.offset, match.span)
      assert.equal(explanation.focus.text, '椅子')
      assert.equal(explanation.paraText, 'そこに椅子に座る。')
      const moved = { ...target, exact: true, hitOffset: a.text.length, charOffset: a.text.length, text: '子' }
      assert.equal(lookupTap(dict, tokenizer, moved)[0].span, '子')
    }
    assert.deepEqual(input, original)
  }
})

test('a chained wrap preserves saved scores and printed readings in their original paragraph', () => {
  const input = page('椅', '子に座る。目を閉じる。' + 'あ。'.repeat(5) + '趣')
  const [second] = input.blocks[1].paragraphs
  input.blocks[1].paragraphs[1] = column(130, '味は読書です。')
  const box = { x: 246, y: 300, w: 12, h: 48 }
  second.ruby = [{ base: '目', start: 5, end: 6, text: 'め', confidence: 1, bounding_box: box }]
  const requests = [...occurrences({ pages: [input] }, dict, tokenizer)]
  for (const request of requests) {
    const { blockIndex, paragraphIndex, wordIndex, key, target, candidates } = request
    input.blocks[blockIndex].paragraphs[paragraphIndex].words[wordIndex].sense_ranking = {
      key, target, lookupVersion: LOOKUP_VERSION, id: candidates[1].id, score: 0.96, second: 0.04,
    }
  }
  const target = tap(input, box)
  assert.equal(target.parts.length, 3)
  assert.equal(target.ruby[0].start, target.paraText.indexOf('目'))
  const [match] = lookupTap(dict, tokenizer, target)
  assert.equal(match.offset, target.hitOffset)
  assert.equal(match.groups[0].entries[0].contextualSenseId, '目2')
  for (const word of [second.words[0], second.words.at(-1)]) {
    const [joined] = lookupTap(dict, tokenizer, tap(input, word.bounding_box))
    assert.equal(joined.span, word.text === '子' ? '椅子' : '趣味')
    assert.equal(joined.ranking, null)
  }
})

test('unrelated kana readings cannot override a grammatical word at a column break', () => {
  const input = page('心配ない', 'し、気にしない。')
  const right = input.blocks[0].paragraphs[1]
  const words = { ない: [{ headword: '無い', pos: ['adj-i'] }], ないし: [{ headword: '乃至', pos: ['conj'] }] }
  const target = tap(input, right.words.at(-1).bounding_box)
  assert.equal(target.parts.length, 2)
  assert.equal(lookupTap(words, tokenizer, target)[0].span, 'ない')
})

test('a split report keeps the full そうです expression and ranks hearsay before agreement', () => {
  const input = page('描いたそ', 'うです。青い絵だ。')
  const entry = {
    headword: 'そうです', pos: ['int', 'exp'],
    senses: [{ id: 'yes', pos: ['int'], glosses: ['that is so'] },
      { id: 'report', pos: ['exp'], glosses: ['I hear that'] }],
  }
  const words = { そうです: [entry], そう: noun('左右', 'そう') }
  for (const word of [input.blocks[0].paragraphs[1].words.at(-1), input.blocks[1].paragraphs[0].words[0]]) {
    const target = tap(input, word.bounding_box)
    const [match] = lookupTap(words, tokenizer, target)
    assert.equal(match.span, 'そうです')
    assert.equal(match.groups[0].entries[0].senses[0].id, 'report')
    assert.equal(match.groups[0].entries[0].contextualSenseId, undefined)
    const explanation = createExplanationSelector([input], 0, target)(match.offset, match.span)
    assert.equal(explanation.focus.text, 'そうです')
  }
  assert.equal(entry.senses[0].id, 'yes')
})

test('use the surrounding grammar for split kana adjectives and noun + particle', () => {
  const words = {
    ほがらか: [{ headword: '朗らか', common: true, pos: ['adj-na'] }],
    がら: noun('柄', 'がら'), 今日: noun('今日', 'きょう'),
    今日は: [{ headword: '今日は', readings: ['こんにちは'], pos: ['int'] }],
  }
  for (const [left, right, expected] of [
    ['ほが', 'らかな青空だ。', 'ほがらか'], ['今', '日は曇りです。', '今日'],
  ]) {
    const input = page(left, right)
    for (const word of [input.blocks[0].paragraphs[1].words.at(-1), input.blocks[1].paragraphs[0].words[0]]) {
      const [match] = lookupTap(words, tokenizer, tap(input, word.bounding_box))
      assert.equal(match.span, expected)
    }
  }
})

test('a repeated inset margin supports kanji compounds but not arbitrary kana joins', () => {
  for (const [last, next, expected] of [['間', '接的に伝える。', 1], ['な', 'い。次の話です。', 0]]) {
    const input = page(last, next)
    const [before, after] = input.blocks
    for (const p of [before.paragraphs[0], ...after.paragraphs]) {
      for (const w of p.words) w.bounding_box.y += 50
    }
    assert.equal(lookupParagraphs(input).filter(r => r.parts).length, expected)
  }
})

test('exclude manga, sparse panels, missing blocks, indentation and non-adjacent columns', () => {
  for (const alter of [
    input => { input.blocks[0].manga = true },
    input => { input.blocks.splice(1, 0, { paragraphs: [] }) },
    (_, a) => { a.words.splice(4, 14) },
    (input, a) => {
      input.blocks[0].paragraphs[0] = column(340, 'あ。'.repeat(11))
      a.words.splice(-2, 1)
      a.words.at(-1).bounding_box.y -= 50
    },
    (_, a, b) => { b.words[0].bounding_box.y += 50 },
    (_, a, b) => { b.words[0].bounding_box.x -= 70 },
    (_, a, b) => { b.words[0].bounding_box.x += 140 },
    (_, a, b) => { b.text = '「' + b.text.slice(1) },
  ]) {
    const input = page()
    alter(input, input.blocks[0].paragraphs[1], input.blocks[1].paragraphs[0])
    assert.deepEqual(lookupParagraphs(input), readingParagraphs(input), String(alter))
  }
})
