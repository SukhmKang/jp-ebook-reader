import test from 'node:test'
import assert from 'node:assert/strict'
import { deinflect, dictionaryTermsForCandidate, entryMatchesConditions } from '../src/utils/deinflect.js'

function matches(surface, lemma, pos) {
  return deinflect(surface).flatMap(dictionaryTermsForCandidate).some(
    ([term, flags]) => term === lemma && entryMatchesConditions([pos], flags)
  )
}

test('kanji stems before ながら or に allow ichidan verbs only', () => {
  assert.ok(matches('見', '見る', 'v1'))
  assert.ok(matches('寝', '寝る', 'v1'))
  assert.ok(!matches('走', '走る', 'v5r'))
})

test('honorific commands and polite forms require the right godan subclass', () => {
  assert.ok(matches('なさい', 'なさる', 'v5aru'))
  assert.ok(matches('おっしゃい', 'おっしゃる', 'v5aru'))
  assert.ok(matches('ご覧なさいました', 'ご覧なさる', 'v5aru'))
  assert.ok(matches('なさった', 'なさる', 'v5aru'))
  assert.ok(!matches('帰い', '帰る', 'v5r'))
})

test('emphatic and imperative adjective forms keep adjective restrictions', () => {
  assert.ok(matches('怖くって', '怖い', 'adj-i'))
  assert.ok(matches('少なかれ', '少ない', 'adj-i'))
  assert.ok(!matches('怖くって', '怖い', 'n'))
})

test('only suru-compatible candidates can match a suru noun stem', () => {
  assert.ok(matches('勉強する', '勉強', 'vs'))
  assert.ok(matches('勉強させられました', '勉強', 'vs'))
  assert.ok(!matches('勉強すった', '勉強', 'vs'))
})
