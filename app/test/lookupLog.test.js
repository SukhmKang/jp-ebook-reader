import { test } from 'node:test'
import assert from 'node:assert/strict'
import { lookupLog } from '../src/utils/lookupLog.js'

test('history spans unlimited dates, shows the latest first and ignores obsolete trial predictions', () => {
  const events = Array.from({ length: 10 }, (_, i) => ({
    key: '一間|ひとま', at: i + 2, day: '2026-12-' + (10 + i),
  }))
  const earlier = { key: '一間|いっけん', at: 1, day: events[0].day }
  const log = lookupLog([
    { id: 'earlier', value: earlier },
    ...events.map((value, i) => ({ id: String(i), value, rev: 2, dirty: 1 })).reverse(),
    { id: 'withdrawn', value: null },
    { id: 'exclude:一間|ひとま', value: false },
    { id: 'exclude:一間|いっけん', value: true },
  ])
  assert.deepEqual(log, {
    lookups: 11,
    readingDays: 10,
    words: [
      { key: '一間|ひとま', term: '一間', reading: 'ひとま', excluded: false, attempts: events },
      { key: '一間|いっけん', term: '一間', reading: 'いっけん', excluded: true, attempts: [earlier] },
    ],
  })
})

test('an exclusion can be undone even if the original lookup was corrected or withdrawn', () => {
  const row = { id: 'exclude:鞄|かばん', value: true }
  assert.deepEqual(lookupLog([row]), {
    lookups: 0,
    readingDays: 0,
    words: [{ key: '鞄|かばん', term: '鞄', reading: 'かばん', excluded: true, attempts: [] }],
  })
  assert.deepEqual(lookupLog([{ ...row, value: false }]).words, [])
})
