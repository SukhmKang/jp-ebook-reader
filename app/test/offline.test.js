import assert from 'node:assert/strict'
import test from 'node:test'
import { fetchOcrJson, parseOcrJson } from '../src/utils/r2.js'
import { readerDevice } from '../src/utils/device.js'
import { readerAsset } from '../src/utils/readerApi.js'
import {
  canReplaceOcr,
  createDictionaryCache,
  DICT_VERSION,
  shouldRefreshOcr,
  writePdf,
} from '../src/utils/offline.js'

const dictionary = {
  __meta__: { version: DICT_VERSION },
  terms: { 鞄: ['1'] },
  entries: { 1: { headword: '鞄' } },
}

const unavailable = async () => { throw new Error('network or storage unavailable') }
const assets = 'https://api.sknitterinstance.com/reader/api/assets'
const download = 'https://jp-ebook-reader.pages.dev/reader-download'
const token = 'a'.repeat(64)
const ticket = 'b'.repeat(64)

test('a downloaded dictionary opens without any network request or write', async () => {
  const calls = []
  const cache = createDictionaryCache({
    read: async () => ({ data: dictionary, version: DICT_VERSION }),
    download: async () => calls.push('download'),
    write: async () => calls.push('write'),
  })
  assert.deepEqual(await cache.get(), { data: dictionary, cached: true })
  assert.deepEqual(calls, [])
})

test('a cold start offline can retry, and simultaneous consumers share a single load', async () => {
  let attempts = 0
  const writes = []
  const cache = createDictionaryCache({
    read: async () => null,
    download: async () => {
      if (++attempts === 1) throw new Error('offline')
      return dictionary
    },
    write: async (...args) => writes.push(args),
  })
  const first = cache.get()
  assert.equal(cache.get(), first)
  await assert.rejects(first, /offline/)
  assert.equal(cache.current, null)
  const [library, popup] = await Promise.all([cache.get(), cache.get()])
  assert.equal(library, popup)
  assert.equal(library, cache.current)
  assert.equal(library.cached, true)
  assert.equal(attempts, 2)
  assert.deepEqual(writes, [[dictionary, DICT_VERSION]])
})

test('prior flat dictionaries survive offline or malformed upgrades', async () => {
  const data = { 鞄: [{ reading: 'かばん' }] }
  for (const download of [unavailable, async () => ({ error: 'incomplete' })]) {
    const cache = createDictionaryCache({
      read: async () => ({ data, version: 3 }),
      download,
      write: unavailable,
    })
    assert.deepEqual(await cache.get(), { data, cached: true })
  }
})

test('storage errors still allow live lookup without claiming offline readiness', async () => {
  const cache = createDictionaryCache({ read: unavailable, download: async () => dictionary, write: unavailable })
  assert.deepEqual(await cache.get(), { data: dictionary, cached: false })
})

test('skip repeated large OCR downloads, refresh missing and incompatible copies', () => {
  const pages = new Array(528)
  const day = 24 * 60 * 60 * 1000
  const checked = { ocrCheckedAt: day, ocrCheckedLookupVersion: 3 }
  assert.equal(shouldRefreshOcr({ ocrCheckedAt: day }, pages, 528, day + 1), true)
  assert.equal(shouldRefreshOcr(checked, pages, 528, day + 1), false)
  assert.equal(shouldRefreshOcr(checked, pages, 528, 2 * day), true)
  assert.equal(shouldRefreshOcr(checked, null, 528, day + 1), true)
  assert.equal(shouldRefreshOcr(checked, pages, 529, day + 1), true)
  assert.equal(shouldRefreshOcr({ senseReranker: { lookupVersion: 1 } }, pages, 528), true)
  const v2 = { ...checked, senseReranker: { lookupVersion: 2 } }
  assert.equal(shouldRefreshOcr(v2, pages, 528, day + 1), false)
  assert.equal(shouldRefreshOcr(v2, pages, 528, 2 * day), true)
  const v3 = { ...checked, senseReranker: { lookupVersion: 3 } }
  assert.equal(shouldRefreshOcr(v3, pages, 528, day + 1), false)
  assert.equal(shouldRefreshOcr(v3, pages, 528, 2 * day), true)
})

test('new stars can arrive the same day without changing the OCR revision', () => {
  const pages = [{ width: 120, full_text: '声' }]
  const book = { ocrCheckedAt: 5000, ocrCheckedLookupVersion: 3, ocrModifiedAt: 4000, ocrRevision: 2 }
  const senseReranker = { lookupVersion: 3, model: 'typesafe/jev-1.16', revision: 1, dictionarySha256: 'sha' }
  const ranked = { pages: [{ ...pages[0], height: 240 }], senseReranker, ocrRevision: 2 }
  for (const version of [0, 2]) {
    const cached = version ? { ...book, senseReranker: { lookupVersion: version } } : book
    assert.equal(shouldRefreshOcr(cached, pages, 1, 5001), true)
    assert.equal(canReplaceOcr(ranked, pages, 1, version, 2), true)
  }
  assert.equal(shouldRefreshOcr({ ...book, senseReranker }, pages, 1, 5001), false)
})

test('one-byte GET avoids large downloads and only the authorizer receives the device token', async t => {
  const when = Date.UTC(2026, 11, 16)
  const headers = { 'Last-Modified': new Date(when).toUTCString() }
  const calls = []
  const book = { filename: 'a b', ocr_revision: 1, pages: [null] }
  t.mock.method(readerDevice, 'deviceToken', async () => token)
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    assert.equal(options.cache, 'no-store')
    assert.equal(options.credentials, 'omit')
    assert.equal(options.redirect, 'error')
    assert.equal(options.referrerPolicy, 'no-referrer')
    if (url === assets) {
      calls.push('ticket')
      assert.equal(options.method, 'POST')
      assert.equal(options.headers.Authorization, 'Bearer ' + token)
      assert.deepEqual(JSON.parse(options.body), { kind: 'ocr', filename: book.filename })
      return Response.json({ url: download, ticket })
    }
    assert.equal(url, download)
    assert.equal(options.method ?? 'GET', 'GET')
    assert.equal(options.headers['X-Reader-Ticket'], ticket)
    assert.equal(new Headers(options.headers).has('Authorization'), false)
    assert.equal(options.body, undefined)
    const range = options.headers?.Range
    calls.push(range ?? 'full')
    return range ? new Response('{', { status: 206, headers }) : Response.json(book, { headers })
  })
  assert.equal(await fetchOcrJson(book.filename, when), null)
  assert.deepEqual(calls, ['ticket', 'bytes=0-0'])
  const update = await fetchOcrJson(book.filename, when - 1000)
  assert.equal(update.ocrModifiedAt, when)
  assert.equal(update.ocrRevision, 1)
  assert.deepEqual(calls, ['ticket', 'bytes=0-0', 'ticket', 'bytes=0-0', 'full'])
})

test('a revoked device cannot fetch OCR or dictionary data through a public fallback', async t => {
  t.mock.method(readerDevice, 'deviceToken', async () => token)
  const reject = t.mock.method(readerDevice, 'rejectDevice', async () => {})
  const request = t.mock.method(globalThis, 'fetch', async url => {
    assert.equal(url, assets)
    return new Response('', { status: 401 })
  })
  const revoked = { name: 'PairingRequiredError' }
  await assert.rejects(fetchOcrJson('book'), revoked)
  await assert.rejects(readerAsset({ kind: 'dictionary', version: DICT_VERSION }), revoked)
  assert.deepEqual(reject.mock.calls.map(x => x.arguments), [[token], [token]])
  assert.equal(request.mock.callCount(), 2)
})

test('downloads reject an unexpected ticket or destination without forwarding any credentials', async t => {
  t.mock.method(readerDevice, 'deviceToken', async () => token)
  let authorization
  const request = t.mock.method(globalThis, 'fetch', async url => {
    assert.equal(url, assets)
    return Response.json(authorization)
  })
  for (authorization of [
    { url: 'https://other.example/reader-download', ticket },
    { url: download + '?unexpected', ticket },
    { url: download, ticket: 'expired' },
    { url: download },
  ]) await assert.rejects(fetchOcrJson('book'), /Invalid reader download/)
  assert.equal(request.mock.callCount(), 4)
})

test('an expired download ticket does not revoke the permanent device credential', async t => {
  t.mock.method(readerDevice, 'deviceToken', async () => token)
  const reject = t.mock.method(readerDevice, 'rejectDevice', async () => {})
  t.mock.method(globalThis, 'fetch', async url => {
    if (url === assets) return Response.json({ url: download, ticket })
    assert.equal(url, download)
    return new Response('', { status: 401 })
  })
  await assert.rejects(fetchOcrJson('book'), /Could not download OCR/)
  assert.equal(reject.mock.callCount(), 0)
})

test('OCR updates repair missing pages independently of the ranking version', () => {
  const page = { width: 100, height: 100, full_text: '鞄', blocks: [{ paragraphs: [] }] }
  const raw = { filename: 'book', pages: [page, null], page_count: 2 }
  const cached = parseOcrJson('book', raw)
  assert.equal(cached.ocrRevision, 0)
  assert.throws(() => parseOcrJson('other', raw))
  assert.throws(() => parseOcrJson('book', { ...raw, page_count: 3 }))
  assert.throws(() => parseOcrJson('book', { ...raw, ocr_revision: '1' }))
  assert.throws(() => parseOcrJson('book', { ...raw, pages: [page, {}] }))
  assert.throws(() => parseOcrJson('book', { ...raw, pages: [page, { ...page, page_index: 0 }] }))
  for (const version of [0, 2]) {
    const update = parseOcrJson('book', {
      ...raw, pages: [page, page], ocr_revision: 1,
      sense_reranker: version ? { lookupVersion: version } : null,
    })
    assert.equal(canReplaceOcr(update, cached.pages, 2, version, 0), true)
    assert.equal(canReplaceOcr(update, cached.pages, 2, version, 1), false)
    assert.equal(canReplaceOcr(update, cached.pages, 2, version, 2), false)
    const partial = { ...update, pages: [cached.pages[1], page] }
    assert.equal(canReplaceOcr(partial, cached.pages, 2, version), false)
  }
  assert.equal(canReplaceOcr({ ...cached, ocrRevision: 1 }, cached.pages, 2, 2), false)
  const olderText = { ...cached, senseReranker: { lookupVersion: 3 } }
  assert.equal(canReplaceOcr(olderText, cached.pages, 2, 2, 1), false)
})

test('background refresh never displaces matching OCR with a different page count or stale rankings', () => {
  const pages = [{}, {}]
  assert.equal(canReplaceOcr({ pages }, pages, 2), false)
  assert.equal(canReplaceOcr({ pages }, null, 2), true)
  assert.equal(canReplaceOcr({ pages }, [{}], 2), true)
  const update = { pages, senseReranker: { lookupVersion: 2 } }
  assert.equal(canReplaceOcr(update, pages, 2), true)
  assert.equal(canReplaceOcr(update, pages, 3), false)
  assert.equal(canReplaceOcr(null, pages, 2, 2), false)
  assert.equal(canReplaceOcr(update, pages, 2, 2), false)
  assert.equal(canReplaceOcr({ pages, senseReranker: { lookupVersion: 3 } }, pages, 2, 2), false)
})

test('WebKit File/Blob storage errors retry with bytes in a new transaction', async () => {
  const pdf = new Blob(['sample'])
  for (const name of ['UnknownError', 'DataCloneError']) {
    const writes = []
    await writePdf(pdf, async (record) => {
      writes.push(record)
      if (record.blob) throw new DOMException('File storage unsupported', name)
    })
    assert.deepEqual(writes, [{ blob: pdf }, { bytes: await pdf.arrayBuffer() }])
  }
})

test('a quota failure does not copy the entire PDF into memory to retry', async () => {
  const quota = new DOMException('Full', 'QuotaExceededError')
  const file = { arrayBuffer: () => assert.fail('unexpected PDF copy') }
  await assert.rejects(writePdf(file, async () => { throw quota }), quota)
})

test('Jev updates follow OCR and decision revisions and recover legacy imports once', () => {
  const pages = [{}, {}]
  const metadata = { model: 'typesafe/jev-1.16', dictionarySha256: 'sha', revision: 2, lookupVersion: 3 }
  const update = { pages, senseReranker: metadata, ocrRevision: 1 }
  assert.equal(canReplaceOcr(update, pages, 2, 2, 1), true)
  assert.equal(canReplaceOcr(update, pages, 2, 3, 1, 1), true)
  assert.equal(canReplaceOcr(update, pages, 2, 3, 1, 2), false)
  assert.equal(canReplaceOcr(update, pages, 2, 3, 1, 2, true), true)
  assert.equal(canReplaceOcr(update, pages, 2, 3, 1, 3), false)
  assert.equal(canReplaceOcr(update, pages, 2, 3, 2, 1), false)
  for (const change of [{ revision: 0 }, { model: 'old' }, { lookupVersion: 4 }]) {
    assert.equal(canReplaceOcr({ ...update, senseReranker: { ...metadata, ...change } }, pages, 2, 2), false)
  }
})
