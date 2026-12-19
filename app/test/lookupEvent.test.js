import { test } from 'node:test'
import assert from 'node:assert/strict'
import { createLookupSession, lookupDetails } from '../src/utils/lookupEvent.js'
import { lookupTap } from '../src/utils/readerLookup.js'

const tap = { bookId: 'book_1', pageNumber: 87, paraText: '読んだ本を貸した', charOffset: 0 }
const dict = {
  読む: [{ headword: '読む', pos: ['v5m'], readings: ['よむ'] }],
  よむ: [{ headword: '読む', pos: ['v5m'], readings: ['よむ'] }],
  鞄: [{ headword: '鞄', readings: ['カバン'] }],
}
const [read] = lookupTap(dict, null, tap)
const [bag] = lookupTap(dict, null, { ...tap, paraText: '鞄です' })

test('only a kanji-bearing match counts and its inflections share a key', () => {
  const [plain] = lookupTap(dict, null, { ...tap, paraText: '読む' })
  const [kana] = lookupTap(dict, null, { ...tap, paraText: 'よむ' })
  assert.equal(lookupDetails(kana, tap), null)
  assert.equal(lookupDetails(undefined, tap), null)
  assert.equal(lookupDetails(plain, tap).key, lookupDetails(read, tap).key)
  assert.deepEqual(lookupDetails(read, tap), {
    term: '読む', surface: '読んだ', key: '読む|よむ', reading: 'よむ',
    book: 'book_1', page: 87, manual: false, sense: '', name: false,
  })
  assert.equal(lookupDetails(read, tap, true).surface, '読む')
  assert.equal(lookupDetails(bag, tap).key, '鞄|かばん')
})

test('use selected kanji spelling and supply only a starred gloss', () => {
  const entry = {
    headword: '聞く', readings: ['きく'], senses: [{ id: '1', glosses: ['to listen'] }],
  }
  const match = { span: '聴いた', groups: [{ term: '聴く', entries: [entry] }] }
  assert.equal(lookupDetails(match, tap).term, '聴く')
  assert.equal(lookupDetails(match, tap).sense, '')
  entry.contextualSenseId = '1'
  assert.equal(lookupDetails(match, tap).sense, 'to listen')
})

function sessionFixture() {
  let ms = 0
  let id = 0
  const session = createLookupSession({
    clock: () => ms,
    wall: () => new Date(2026, 11, 19, 23, 59, 59).getTime() + ms,
    uuid: () => String(++id),
  })
  return { ...session, advance(n) { ms += n } }
}

test('time the visible result only, ignoring dictionary loading, editing and background time', () => {
  const session = sessionFixture()
  session.show()
  session.advance(100)
  session.select(lookupDetails(read, tap), 0, false)
  session.mark('scroll')
  session.advance(300)
  session.select(lookupDetails(read, tap), 0, true)
  session.advance(2500)
  session.mark('explain')
  const early = session.hide()
  assert.equal(early.ms, 300)
  assert.equal(early.day, '2026-12-19')
  assert.equal(early.explain, false)
  assert.equal(session.hide(), null)
  session.advance(5000)
  session.show()
  session.select(lookupDetails(read, tap), 0, false)
  session.mark('expanded')
  session.advance(1200)
  const last = session.hide()
  assert.deepEqual(last, { ...early, ms: 1500, expanded: true, scroll: true })
})

test('a corrected result replaces the checkpoint and starts over with fresh signals', () => {
  const session = sessionFixture()
  session.select(lookupDetails(read, tap), 0, false)
  session.show()
  session.mark('scroll')
  session.mark('expanded')
  session.advance(3000)
  const first = session.hide()
  session.show()
  session.select(lookupDetails(bag, tap), 1, false)
  session.mark('explain')
  session.advance(750)
  const last = session.hide()
  assert.equal(last.id, first.id)
  assert.equal(last.term, '鞄')
  assert.equal(last.day, '2026-12-20')
  assert.equal(last.ms, 750)
  assert.equal(last.explain, true)
  assert.equal(last.scroll || last.expanded, false)
  session.show()
  session.select(null, 2, false)
  assert.deepEqual(session.hide(), { withdraw: first.id })
})
