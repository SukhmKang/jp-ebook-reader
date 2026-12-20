import assert from 'node:assert/strict'
import { randomBytes } from 'node:crypto'
import test from 'node:test'
import { bookKey, createGrants } from '../src/assets.js'
import { openDeviceStore } from '../src/devices.js'

test('asset keys are literal top-level OCR names or the supported dictionary version only', () => {
  const ocr = filename => bookKey({ kind: 'ocr', filename })
  for (const invalid of [null, undefined, [], 'ocr', true, {}]) assert.equal(bookKey(invalid), null)
  assert.equal(bookKey({ kind: 'dictionary', version: 4 }), 'jmdict-v4.json')
  for (const version of [3, 5, '4', undefined]) assert.equal(bookKey({ kind: 'dictionary', version }), null)
  assert.equal(bookKey({ kind: 'other', filename: 'abc' }), null)
  assert.equal(ocr('本の名前 3.5'), '本の名前 3.5.json')
  assert.equal(ocr('本'.repeat(339) + 'ab'), '本'.repeat(339) + 'ab.json')
  for (const value of [null, 1, [], {}, '', ' ', '.hidden', '..', '/book', 'a/b', 'a\\b',
    'backups/ocr/name', 'a\nb', 'a\0b', '\ud800', '本'.repeat(340), 'jmdict', 'jmdict-v2', 'JMDICT-V4']) {
    assert.equal(ocr(value), null)
  }
})

test('opaque grants are bound to one object, one optional check, and one full download', () => {
  const grants = createGrants({ active: id => id === 1 })
  const book = grants.issue(1, 'private-book.json')
  const dict = grants.issue(1, 'jmdict-v4.json')
  assert.deepEqual(Object.keys(book).sort(), ['ticket', 'url'])
  assert.equal(book.url, 'https://jp-ebook-reader.pages.dev/reader-download')
  assert.match(book.ticket, /^[0-9a-f]{64}$/)
  assert.notEqual(book.ticket, dict.ticket)
  assert.equal(grants.redeem(randomBytes(32).toString('hex'), false), null)
  assert.equal(grants.redeem(book.ticket, 'true'), null)
  assert.equal(grants.redeem(book.ticket, true), 'private-book.json')
  assert.equal(grants.redeem(book.ticket, true), null)
  assert.equal(grants.redeem(dict.ticket, false), 'jmdict-v4.json')
  assert.equal(grants.redeem(dict.ticket, true), null)
  assert.equal(grants.redeem(book.ticket, false), 'private-book.json')
  assert.equal(grants.redeem(book.ticket, false), null)
})

test('a partial check cannot extend a ticket beyond its two-minute lifetime', () => {
  let now = 0
  const grants = createGrants({ active: () => true }, () => now)
  const checked = grants.issue(1, 'checked.json')
  const fresh = grants.issue(1, 'fresh.json')
  now = 119999
  assert.equal(grants.redeem(checked.ticket, true), 'checked.json')
  now++
  assert.equal(grants.redeem(checked.ticket, false), null)
  assert.equal(grants.redeem(fresh.ticket, true), null)
  assert.equal(grants.redeem(fresh.ticket, false), null)
})

test('bounded ticket storage releases expired slots without evicting a valid ticket', () => {
  let now = 0
  const grants = createGrants({ active: () => true }, () => now)
  const first = grants.issue(1, 'first.json')
  for (let i = 1; i < 256; i++) assert.ok(grants.issue(1, 'a.json'))
  assert.equal(grants.issue(1, 'extra.json'), null)
  assert.equal(grants.redeem(first.ticket, true), 'first.json')
  now = 120000
  assert.ok(grants.issue(1, 'after.json'))
})

test('revoking the real paired device invalidates outstanding downloads immediately', t => {
  const devices = openDeviceStore(':memory:')
  t.after(() => devices.close())
  const grants = createGrants(devices)
  const invite = devices.issue('tablet')
  const token = randomBytes(32).toString('hex')
  assert.equal(devices.pair(invite.code, token, '192.0.2.1'), 'ok')
  const id = devices.deviceId(token)
  const book = grants.issue(id, 'book.json')
  const dict = grants.issue(id, 'jmdict-v4.json')
  assert.ok(!JSON.stringify(book).includes(token))
  assert.equal(grants.redeem(token, false), null)
  assert.equal(grants.redeem(book.ticket, true), 'book.json')
  assert.equal(devices.revoke(id), true)
  assert.equal(grants.redeem(book.ticket, false), null)
  assert.equal(grants.redeem(dict.ticket, true), null)
  assert.equal(grants.redeem(dict.ticket, false), null)
})
