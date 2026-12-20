import test from 'node:test'
import assert from 'node:assert/strict'
import { stretchedKana } from '../src/utils/stretchedKana.js'

function entry(headword, reading) {
  return { headword, common: true, readings: [reading] }
}
const adjective = entry('新しい', 'あたらしい')
const dict = {
  あたらしい: [adjective],
  しあわせ: [entry('幸せ', 'しあわせ')],
  おはよう: [entry('お早う', 'おはよう')],
  ございます: [entry('御座います', 'ございます')],
  おはようございます: [entry('お早うございます', 'おはようございます')],
}
const lookup = term => dict[term] ?? []

test('held notes and hiragana resolve to the same word with original UTF-16 offsets', () => {
  const span = 'あーたーらしーいー'
  const prefix = '𠮷「'
  const text = prefix + span + 'あーさが'
  for (let i = 0; i < span.length; i++) {
    const match = stretchedKana(text, prefix.length + i, lookup)
    assert.deepEqual(match, {
      span, offset: prefix.length, groups: [{ span, term: 'あたらしい', entries: [adjective] }],
      ranking: null, uncertain: false, name: null,
    })
  }
  for (const i of [0, prefix.length - 1, prefix.length + span.length, text.length - 1]) {
    assert.equal(stretchedKana(text, i, lookup), null)
  }
})

test('prefer the complete greeting and leave a following particle out of the match', () => {
  const greeting = 'おーはーよーうーごーざーいます'
  for (let i = 0; i < greeting.length; i++) {
    assert.equal(stretchedKana(greeting, i, lookup).span, greeting)
  }
  assert.equal(stretchedKana('しーあわーせはー', 1, lookup).span, 'しーあわーせ')
  assert.equal(stretchedKana('しーあわーせはー', 6, lookup), null)
})

test('never combine across punctuation or script changes or count a single held vowel twice', () => {
  for (const text of [
    'あたらしい', 'あーたらしい', 'あーたらしいー', 'あーーたらしい', 'アータラシーイ',
    'コーヒー', 'あーた、らしーい', 'あーた らしーい', 'あーたラしーい', 'あーたーら',
  ]) {
    for (let i = 0; i < text.length; i++) assert.equal(stretchedKana(text, i, lookup), null, text)
  }
})

test('require a single common exact reading and preserve literal dictionary spellings', () => {
  const text = 'あーたーらしーい'
  for (const entries of [
    [], [adjective, { ...adjective, common: false }], [{ ...adjective, common: false }],
    [{ ...adjective, readings: ['べつ'] }],
  ]) {
    assert.equal(stretchedKana(text, 3, term => term === 'あたらしい' ? entries : []), null)
  }
  assert.equal(stretchedKana(text, 3, term => term === text ? [entry(text, text)] : lookup(term)), null)
})
