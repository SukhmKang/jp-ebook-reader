import { openDB } from 'idb'
import { writePdf } from './utils/offline'

const DB_NAME = 'manga-reader'
const DB_VERSION = 3

let dbPromise = null

function getDB() {
  if (!dbPromise) {
    dbPromise = openDB(DB_NAME, DB_VERSION, {
      terminated() { dbPromise = null },
      upgrade(db, oldVersion) {
        if (oldVersion < 1) {
          db.createObjectStore('books', { keyPath: 'id' })
          db.createObjectStore('pages', { keyPath: 'id' })
          db.createObjectStore('ocr', { keyPath: 'id' })
        }
        if (oldVersion < 2) {
          db.createObjectStore('pdfs', { keyPath: 'id' })
        }
        if (oldVersion < 3) {
          db.createObjectStore('dict', { keyPath: 'id' })
        }
      },
    }).catch((error) => {
      dbPromise = null
      throw error
    })
  }
  return dbPromise
}

// Books
export async function saveBook(book) {
  const db = await getDB()
  await db.put('books', book)
}

// Import and refresh in one transaction. A failed write must never leave
// new metadata pointing at old (or absent) OCR or an older PDF.
export async function saveBookData(book, pages, pdf) {
  if (!pdf) return saveBookRecords(book, pages)
  return writePdf(pdf, (record) => saveBookRecords(book, pages, record))
}

async function saveBookRecords(book, pages, pdf) {
  const db = await getDB()
  const stores = pdf ? ['books', 'ocr', 'pdfs', 'pages'] : ['books', 'ocr']
  const tx = db.transaction(stores, 'readwrite')
  try {
    if (pdf) {
      await tx.objectStore('pdfs').put({ id: book.id, ...pdf })
      await tx.objectStore('pages').delete(`${book.id}:0`)
    }
    await tx.objectStore('books').put(book)
    await tx.objectStore('ocr').put({ id: book.id, pages })
    await tx.done
  } catch (error) {
    // Synchronous structured-clone failures don't automatically abort IDB.
    if (!tx.error) {
      try { tx.abort() } catch { /* already finished */ }
    }
    await tx.done.catch(() => {})
    throw error
  }
}

export async function getAllBooks() {
  const db = await getDB()
  return db.getAll('books')
}

export async function deleteBook(bookId) {
  const db = await getDB()
  const tx = db.transaction(['books', 'pages', 'ocr', 'pdfs'], 'readwrite')
  await tx.objectStore('books').delete(bookId)
  await tx.objectStore('ocr').delete(bookId)
  await tx.objectStore('pdfs').delete(bookId)

  // Delete all pages for this book (legacy image storage)
  const pageStore = tx.objectStore('pages')
  let cursor = await pageStore.openCursor()
  while (cursor) {
    if (cursor.value.bookId === bookId) await cursor.delete()
    cursor = await cursor.continue()
  }
  await tx.done
}

// Pages
export async function savePage(bookId, pageIndex, imageData) {
  const db = await getDB()
  await db.put('pages', { id: `${bookId}:${pageIndex}`, bookId, pageIndex, imageData })
}

export async function getPage(bookId, pageIndex) {
  const db = await getDB()
  const record = await db.get('pages', `${bookId}:${pageIndex}`)
  return record?.imageData ?? null
}

// PDF blob or raw bytes (on-demand rendering)
export async function savePdf(bookId, blob) {
  const db = await getDB()
  await writePdf(blob, (record) => db.put('pdfs', { id: bookId, ...record }))
}

export async function getPdf(bookId) {
  const db = await getDB()
  const record = await db.get('pdfs', bookId)
  return record?.blob ?? record?.bytes ?? null
}

// Dictionary
export async function saveDict(data, version) {
  const db = await getDB()
  await db.put('dict', { id: 'jmdict', data, version })
}

export async function getDict() {
  const db = await getDB()
  const record = await db.get('dict', 'jmdict')
  if (!record) return null
  return { data: record.data, version: record.version ?? null }
}

// Keep local repairs separate from the base OCR, so saving one page doesn't
// rewrite the book. deleteBook already removes all records with this bookId.
export async function saveOcrRepair(bookId, count, index, page) {
  const db = await getDB()
  await db.put('pages', { id: `${bookId}:ocr:${count}:${index}`, bookId, page })
}

export async function restoreOcrRepairs(bookId, pages) {
  if (!pages) return pages
  const missing = []
  pages.forEach((page, i) => { if (!page?.width && !page?.blocks?.length) missing.push(i) })
  if (!missing.length) return pages
  const db = await getDB()
  const result = pages.slice()
  await Promise.all(missing.map(async i => {
    const record = await db.get('pages', `${bookId}:ocr:${pages.length}:${i}`).catch(() => null)
    if (record?.page) result[i] = record.page
  }))
  return result
}

export async function getOcr(bookId) {
  const db = await getDB()
  const record = await db.get('ocr', bookId)
  return record?.pages ?? null
}
