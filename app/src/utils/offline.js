import { LOOKUP_VERSION, SENSE_MODEL } from './senseSelection.js'

// Matches app/scripts/build_dict.js and the versioned object in upload_dict.py.
// v1–3 were flat indexes. Version 4 indexes by entry ID and includes senses.
export const DICT_VERSION = 4

// Single-flight across Library, Reader, and the popup. Only successful loads
// are memoized. A failed first attempt must be retryable without a reload.
export function createDictionaryCache({ read, download, write }) {
  let current = null
  let pending = null

  async function load() {
    const cached = await read().catch(() => null)
    if (cached?.data && cached.version === DICT_VERSION) {
      return { data: cached.data, cached: true }
    }

    let data
    try {
      data = await download(DICT_VERSION)
      if (!data?.terms || !data.entries || data.__meta__?.version !== DICT_VERSION) {
        throw new Error('Unexpected dictionary format')
      }
    } catch (error) {
      // Keep older downloads usable if a dictionary upgrade fails.
      if (cached?.data) return { data: cached.data, cached: true }
      throw error
    }

    // A quota failure must not disable the dictionary we just downloaded.
    try {
      await write(data, DICT_VERSION)
      return { data, cached: true }
    } catch {
      return { data, cached: false }
    }
  }

  return {
    get current() { return current },
    get() {
      if (current) return Promise.resolve(current)
      pending ??= load().then((result) => {
        current = result
        return result
      }).finally(() => { pending = null })
      return pending
    },
  }
}

// Some WebKit storage modes reject File/Blob values even when IndexedDB
// works. Retry as bytes before giving up. Never copy a large PDF on quota
// failures. The callback opens a fresh transaction for the second attempt.
export async function writePdf(file, write) {
  try {
    await write({ blob: file })
  } catch (error) {
    if (!['UnknownError', 'DataCloneError'].includes(error.name)) throw error
    await write({ bytes: await file.arrayBuffer() })
  }
}

// OCR corrections ship independently of the prediction format. Even a
// current or unranked book can get repairs, so check its headers once a day.
const MIN_RANKING_VERSION = 2

// Older readers could record a newer file timestamp before rejecting an
// unsupported format, or import only the first word of a multi-word box.
export function needsLookupMigration(book) {
  return (book.ocrCheckedLookupVersion ?? 0) < LOOKUP_VERSION
}

export function shouldRefreshOcr(book, pages, pageCount, now = Date.now()) {
  if (pages?.length !== pageCount || needsLookupMigration(book)) return true
  // Ranking runs can finish after the PDF was imported. An unranked copy
  // with a server timestamp can check for them with a one-byte range GET.
  if (book.ocrModifiedAt && (book.senseReranker?.lookupVersion ?? 0) < LOOKUP_VERSION) return true
  return now - (book.ocrCheckedAt ?? 0) >= 24 * 60 * 60 * 1000
}

export function canReplaceOcr(fresh, pages, pageCount, currentVersion = 0, currentRevision = 0, currentSenseRevision = 0, migrating = false) {
  if (!pageCount || !Array.isArray(fresh?.pages) || fresh.pages.length !== pageCount) return false
  const incoming = fresh.senseReranker?.lookupVersion ?? 0
  const revision = fresh.ocrRevision ?? 0
  if (!Number.isSafeInteger(incoming) || incoming < 0 || incoming > LOOKUP_VERSION ||
      !Number.isSafeInteger(revision) || revision < 0) return false
  const serial = fresh.senseReranker?.revision ?? 0
  if (incoming === LOOKUP_VERSION && (fresh.senseReranker.model !== SENSE_MODEL ||
      !Number.isSafeInteger(serial) || serial < 1 || !fresh.senseReranker.dictionarySha256)) return false
  if (incoming === currentVersion && serial < currentSenseRevision) return false
  if (pages?.length !== pageCount) return true
  if (incoming < currentVersion || revision < currentRevision) return false
  const newerRankings = incoming >= MIN_RANKING_VERSION &&
    (incoming > currentVersion || (incoming === LOOKUP_VERSION && (serial > currentSenseRevision || migrating)))
  if (!newerRankings && revision === currentRevision) return false

  // Null pages become empty placeholders on import. Never lose a readable
  // page or its tap targets just because the file claims a newer revision.
  return pages.every((page, i) => {
    const next = fresh.pages[i]
    if (page?.width && !(next?.width > 0 && next.height > 0)) return false
    if (page?.full_text && !next?.full_text) return false
    if (page?.blocks?.length && !next?.blocks?.length) return false
    return true
  })
}
