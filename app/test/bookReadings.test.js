import test from 'node:test'
import assert from 'node:assert/strict'
import { bookReadings } from '../src/utils/bookReadings.js'
import { lookupTap } from '../src/utils/readerLookup.js'
import { lookupDetails } from '../src/utils/lookupEvent.js'

function page(kana, x = 144) {
  const word = (text, x, y, w, h) => ({ text, bounding_box: { x, y, w, h } })
  const main = word('香耶', 100, 100, 40, 82)
  const small = word(kana, x, 110, 18, 62)
  const paragraphs = [main, small].map(w => ({ text: w.text, words: [w] }))
  return { width: 1800, height: 2400, blocks: [{ paragraphs }] }
}

test('require consistent small print on different pages of one prose book', () => {
  const first = page('かや')
  const second = page('かや')
  assert.equal(bookReadings([first, null, second]).get('香耶'), 'かや')
  const manga = page('かや')
  manga.blocks[0].manga = true
  for (const other of [first, page('かや', 225), page('かや', 90), manga, null]) {
    assert.equal(bookReadings([first, other]).size, 0)
  }
  assert.equal(bookReadings([first, second, page('こうや')]).size, 0)
  assert.equal(bookReadings([page('かや')]).size, 0)
})

test('offer book readings on either character, without inventing definitions or trial entries', () => {
  const tap = { paraText: '「香耶は', text: '香耶', charOffset: 1, bookReadings: bookReadings([page('かや'), page('かや')]) }
  const dict = { 香: [{ headword: '香', pos: ['n'] }] }
  for (const hitOffset of [1, 2]) {
    const [match] = lookupTap(dict, null, { ...tap, hitOffset })
    assert.equal(match.span, '香耶')
    assert.equal(match.offset, 1)
    assert.deepEqual(match.name, { text: '香耶', reading: 'かや', fromBook: true })
    assert.deepEqual(match.groups, [])
    assert.equal(lookupDetails(match, tap, false), null)
  }
  for (const override of [
    { exact: true }, { manual: true }, { bookReadings: undefined },
    { ruby: [{ start: 1, end: 3, text: 'こうや', base: '香耶', confidence: 1 }] },
  ]) assert.equal(lookupTap(dict, null, { ...tap, ...override })[0].span, '香')
  const full = { ...dict, 香耶: [{ headword: '香耶', pos: ['n'] }] }
  assert.equal(lookupTap(full, null, tap)[0].groups[0].term, '香耶')
})

test('only a complete recognized personal name gets a tokenizer-only reading', () => {
  const token = { start: 0, end: 2, surface_form: '佐藤', pos_detail_1: '固有名詞', pos_detail_2: '人名', reading: 'サトウ' }
  const tap = { text: '佐', paraText: '佐藤は', charOffset: 0 }
  const [match] = lookupTap({}, null, tap, [token])
  assert.deepEqual(match.name, { text: '佐藤', reading: 'サトウ' })
  assert.deepEqual(match.groups, [])
  for (const change of [{ reading: '*' }, { pos_detail_2: '地域' }, { surface_form: '佐', end: 1 }]) {
    assert.deepEqual(lookupTap({}, null, tap, [{ ...token, ...change }]), [])
  }
})
