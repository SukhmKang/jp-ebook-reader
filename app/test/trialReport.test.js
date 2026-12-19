import test from 'node:test'
import assert from 'node:assert/strict'
import { trialReport } from '../src/utils/trialReport.js'

const profile = { kanji: [...'読大学感覚行方人時'], known: ['大学'], asOf: 1 }
const ranks = { 読む: 2000, 感覚: 5000, 行方: 5001 }

function event(term, day = 1, props = {}) {
  return { term, surface: term, key: term + '|', reading: '', day: '2026-12-' + day, ms: 3000, at: day, ...props }
}

function review(...events) {
  const rows = events.map((value, i) => ({ value, id: String(i) }))
  return trialReport({ profile, ranks, rows })
}

test('single-character history gates both the surface and dictionary form, and kana never counts', () => {
  const report = review(event('読む', 1, { surface: 'よむ' }), event('行方', 1, { surface: '行先' }),
    event('学力'), event('大学'), event('行方', 2, { key: 'other', name: true }))
  assert.equal(report.lookups, 4)
  assert.equal(report.candidates, 0)
  assert.deepEqual(report.words.map(w => w.reason), ['Likely name', 'Awaiting 先', 'Awaiting 力', 'Known in Anki'])
})

test('inflections deduplicate and frequent words require three deliberate days, not repeat taps', () => {
  const report = review(event('読む', 1), event('読む', 1, { surface: '読んだ' }),
    event('読む', 2), event('読む', 3, { ms: 999, explain: true }))
  assert.equal(report.candidates, 0)
  assert.equal(report.words.length, 1)
  assert.equal(report.words[0].days, 2)
  const full = review(...report.words[0].attempts, event('読む', 4), event('読む', 5))
  assert.equal(full.candidates, 1)
  assert.equal(full.words[0].qualifiedAt, 4)
})

test('thresholds apply to visible time and intentional interactions', () => {
  const attempts = [event('感覚', 1, { ms: 1000, scroll: true }), event('感覚', 2, { ms: 2999 })]
  assert.equal(review(...attempts).candidates, 0)
  for (const field of ['explain', 'expanded', 'scroll']) {
    assert.equal(review(...attempts, event('感覚', 2, { ms: 1250, [field]: true })).candidates, 1)
  }
  assert.equal(review(event('行方', 1, { ms: 2999 })).candidates, 0)
  assert.equal(review(event('行方'), event('時々')).candidates, 2)
})

test('withdrawal, reversible veto and baseline replays', () => {
  const rows = [{ id: '1', value: event('行方') }, { id: '2', value: null },
    { id: 'exclude:行方|', value: true }]
  assert.equal(trialReport({ profile, ranks, rows }).words[0].reason, 'Marked known')
  rows[2].value = false
  assert.equal(trialReport({ profile, ranks, rows }).candidates, 1)
  assert.equal(trialReport({ profile: { ...profile, known: ['行方'] }, ranks, rows }).candidates, 0)
})
