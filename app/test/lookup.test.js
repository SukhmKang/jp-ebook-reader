import test from 'node:test'
import assert from 'node:assert/strict'

import { deinflect, entryMatchesConditions } from '../src/utils/deinflect.js'
import { buildLookupResults } from '../src/utils/readerLookup.js'
import { selectSense, senseKey } from '../src/utils/senseSelection.js'

function termsFor(source) {
  return new Set(deinflect(source).map(({ term }) => term))
}

test('matches the CLI for common chained conjugations', () => {
  for (const [source, expected] of [
    ['食べなかった', '食べる'],
    ['言われた', '言う'],
    ['読んでいる', '読む'],
    ['書きませんでした', '書く'],
    ['高くなかった', '高い'],
    ['勉強させられました', '勉強する'],
  ]) {
    assert.ok(termsFor(source).has(expected), `${source} should deinflect to ${expected}`)
  }
})

test('validates deinflections against JMdict word classes', () => {
  const verbCandidate = deinflect('読んだ').find(({ term }) => term === '読む')
  const adjectiveCandidate = deinflect('高くない').find(({ term }) => term === '高い')
  assert.ok(verbCandidate)
  assert.ok(adjectiveCandidate)
  assert.equal(entryMatchesConditions(['v5m', 'vt'], verbCandidate.conditions), true)
  assert.equal(entryMatchesConditions(['n'], verbCandidate.conditions), false)
  assert.equal(entryMatchesConditions(['adj-i'], adjectiveCandidate.conditions), true)
})

test('particle lookup excludes unrelated kana homographs', () => {
  const dict = {
    'に': [
      { id: 'cargo', headword: '荷', readings: ['に'], pos: ['n'], meanings: ['cargo'], common: true },
      { id: 'particle', headword: 'に', readings: ['に'], pos: ['prt'], meanings: ['at; in; to'], common: true },
    ],
  }
  const results = buildLookupResults(dict, 'に言われた', '助詞', 'に', 'に')
  assert.deepEqual(results.map(({ term }) => term), ['に'])
  assert.deepEqual(results[0].entries.map(({ id }) => id), ['particle'])
})

test('a longer word beats an isolated OCR fragment labeled as a particle', () => {
  const dict = {
    'や': [{ id: 'particle', headword: 'や', pos: ['prt'], meanings: ['or'] }],
    'やがる': [{ id: 'nerve', headword: 'やがる', pos: ['v5r'], meanings: ['to have the nerve to'] }],
  }
  const results = buildLookupResults(dict, 'やがったんだ', '助詞', 'や', 'や')
  assert.equal(results[0].span, 'やがった')
  assert.equal(results[0].entries[0].id, 'nerve')
})

test('uses longest grammar-valid span and prefers the tokenizer lemma', () => {
  const dict = {
    '言う': [
      { id: 'say', headword: '言う', readings: ['いう'], pos: ['v5u', 'vt'], meanings: ['to say'], common: true },
    ],
  }
  const results = buildLookupResults(dict, '言われたこと', '動詞', '言う', '言われた')
  assert.equal(results[0].span, '言われた')
  assert.equal(results[0].entries[0].headword, '言う')
})

test('contextual ranking moves a sense first without hiding other senses', () => {
  const results = [{
    term: '頭',
    span: '頭',
    entries: [
      {
        id: 'one',
        headword: '頭',
        senses: [
          { id: 'one:1', glosses: ['head'] },
          { id: 'one:2', glosses: ['leader'] },
        ],
        meanings: ['head', 'leader'],
      },
      {
        id: 'two',
        headword: '頭',
        senses: [{ id: 'two:1', glosses: ['counter for large animals'] }],
        meanings: ['counter for large animals'],
      },
    ],
  }]
  const key = senseKey('dict', '頭', 0, '頭', ['one:1', 'one:2', 'two:1'])
  const decision = { lookupVersion: 3, key, target: '頭', id: 'one:2', score: .8, second: .15 }
  const { groups: ranked } = selectSense(results, null, decision, 'dict', '頭', 0)
  assert.deepEqual(ranked[0].entries.map(({ id }) => id), ['one', 'two'])
  assert.deepEqual(ranked[0].entries[0].meanings, ['leader', 'head'])
  assert.equal(ranked[0].entries[0].senses.length, 2)
  assert.equal(ranked[0].entries[0].contextualSenseId, 'one:2')
  assert.equal(ranked[0].entries[1].contextualSenseId, undefined)
  assert.deepEqual(results[0].entries[0].meanings, ['head', 'leader'])

  for (const [dictionary, text, offset, changes] of [
    ['dict', '頭', 0, { lookupVersion: 2 }],
    ['old-dict', '頭', 0, {}],
    ['dict', '頭に', 0, {}],
    ['dict', '頭', 0, { target: '口' }],
    ['dict', '頭', 0, { key: senseKey('dict', '頭', 0, '頭', ['one:1', 'one:2']) }],
    ['dict', '頭', 0, { score: NaN }],
    ['dict', '頭', 0, { id: 'invalid' }],
  ]) {
    const result = selectSense(results, null, { ...decision, ...changes }, dictionary, text, offset)
    assert.equal(result.ranking, null)
    assert.equal(result.groups[0].entries[0].contextualSenseId, undefined)
  }
  for (const changes of [{ id: null }, { score: .59 }, { score: .61, second: .38 }]) {
    const result = selectSense(results, null, { ...decision, ...changes }, 'dict', '頭', 0)
    assert.equal(result.uncertain, true)
    assert.equal(result.groups[0].entries[0].contextualSenseId, undefined)
    assert.equal(result.groups[0].entries[0].meanings[0], 'head')
  }
})
