import { useEffect, useState } from 'react'
import {
  getAllBooks, getPage, getOcr, getPdf, saveBook, saveBookData, savePage, savePdf,
  restoreOcrRepairs, saveOcrRepair,
} from '../db'
import { loadPdfDoc, renderPdfPage } from '../utils/pdfToImages'
import { fetchOcrJson } from '../utils/r2'
import { readRepair } from '../utils/ocrRepair'
import { applyOcrCorrections } from '../utils/ocrCorrections'
import { LOOKUP_VERSION } from '../utils/senseSelection'
import { canReplaceOcr, needsLookupMigration, shouldRefreshOcr } from '../utils/offline'

// Retain only file handles if a browser can't persist large PDFs. Destroy
// decoded documents on close so opening other books doesn't accumulate workers.
const sessionFiles = new Map()

export function forgetPdf(bookId) {
  sessionFiles.delete(bookId)
}

export async function importBook(book, pages, file, replacing) {
  // Don't overwrite a readable offline copy with a corrupt or unrelated PDF.
  if (replacing) {
    const doc = await loadPdfDoc(file)
    const pageCount = doc.numPages
    await doc.destroy()
    if (pageCount !== pages.length) {
      throw new Error(`Expected ${pages.length} PDF pages. The existing book has been kept.`)
    }
  }
  try {
    await saveBookData(book, pages, file)
    forgetPdf(book.id)
    return true
  } catch (err) {
    // Preserve a prior copy if a replacement fails. For a new title, keep
    // the original select-from-Files workflow even when storage is tight.
    if (replacing) throw err
    await saveBookData(book, pages)
    sessionFiles.set(book.id, file)
    return false
  }
}

export function useBookList() {
  const [books, setBooks] = useState([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)
  const [revision, setRevision] = useState(0)

  useEffect(() => {
    let cancelled = false
    getAllBooks().then((items) => {
      if (cancelled) return
      setBooks(items)
      setError(null)
    }).catch(() => {
      if (!cancelled) setError('Cannot access the library. Check browser storage and retry.')
    }).finally(() => {
      if (!cancelled) setLoading(false)
    })
    return () => { cancelled = true }
  }, [revision])

  function reload() {
    setLoading(true)
    setRevision((n) => n + 1)
  }

  return { books, loading, reload, error }
}

function usePdf(book, pdfFile) {
  const [state, setState] = useState({})

  useEffect(() => {
    if (book.storedAs !== 'pdf') return
    let cancelled = false
    let doc
    async function open() {
      const file = pdfFile ?? sessionFiles.get(book.id) ?? await getPdf(book.id)
      if (cancelled) return
      if (!file) {
        setState({ pdfFile })
        return
      }
      doc = await loadPdfDoc(file)
      if (cancelled) {
        await doc.destroy()
        return
      }
      setState({ pdfFile, doc })
      if (pdfFile && pdfFile.name.replace(/\.pdf$/i, '') !== book.id) {
        setState({ pdfFile, doc, warning: 'Different filename. Using this PDF for this session only.' })
        return
      }
      if (pdfFile && doc.numPages === book.pageCount) {
        sessionFiles.set(book.id, pdfFile)
        savePdf(book.id, pdfFile).catch(() => {
          if (!cancelled) setState({ pdfFile, doc, warning: 'Re-select your PDF after reloading. Storage is full or unavailable.' })
        })
      }
    }

    open().catch(() => {
      if (!cancelled) setState({ pdfFile, error: 'Could not open this PDF. Select a local copy to retry.' })
    })
    return () => {
      cancelled = true
      doc?.destroy().catch(() => {})
    }
  }, [book, pdfFile])

  return state.pdfFile === pdfFile ? state : { loading: true }
}

function useOcr(book, pageCount, pdfFile) {
  const [pages, setPages] = useState(null)

  useEffect(() => {
    if (!pageCount) return
    let cancelled = false
    let checking = false
    let current = book
    let cached
    let ready = false

    async function refresh() {
      const version = current.senseReranker?.lookupVersion ?? 0
      // Prefer the server timestamp so clock skew on the device won't
      // suppress updates. Older imports only recorded local timestamps.
      const migrating = needsLookupMigration(current)
      const since = !migrating && cached?.length === pageCount
        ? current.ocrModifiedAt ?? current.ocrCheckedAt ?? current.importedAt : 0
      const fresh = await fetchOcrJson(book.id, since)
      if (cancelled) return
      // Remember the last file examined even if no upgrade applies. This
      // keeps a republished, identical file from downloading every day.
      const updated = {
        ...current, ocrCheckedAt: Date.now(), ocrCheckedLookupVersion: LOOKUP_VERSION,
        ocrModifiedAt: fresh?.ocrModifiedAt ?? current.ocrModifiedAt,
      }
      if (!canReplaceOcr(fresh, cached, pageCount, version, current.ocrRevision,
        current.senseReranker?.revision, migrating)) {
        if (cached?.length === pageCount) {
          await saveBook(updated)
          current = updated
        }
        return
      }
      const restored = await restoreOcrRepairs(book.id, fresh.pages)
      if (cancelled) return
      setPages(applyOcrCorrections(book.id, restored))
      // If a newly selected PDF has a different number of pages, persist
      // it only once the matching OCR is available to save alongside it.
      const next = { ...updated, pageCount, senseReranker: fresh.senseReranker, ocrRevision: fresh.ocrRevision }
      const replacement = pageCount !== current.pageCount ? pdfFile : null
      await saveBookData(next, fresh.pages, replacement)
      if (replacement) forgetPdf(book.id)
      current = next
      cached = restored
    }

    function checkForUpdates() {
      if (!ready || cancelled || checking || !navigator.onLine || document.hidden ||
          !shouldRefreshOcr(current, cached, pageCount)) return
      checking = true
      refresh().catch(() => {
        // Stay readable offline and retry on reconnect or return to the reader.
      }).finally(() => { checking = false })
    }

    async function load() {
      cached = await restoreOcrRepairs(book.id, await getOcr(book.id))
      if (cancelled) return
      setPages(applyOcrCorrections(book.id, cached))
      if (pdfFile && pdfFile.name.replace(/\.pdf$/i, '') !== book.id) return
      ready = true
      checkForUpdates()
    }

    window.addEventListener('online', checkForUpdates)
    document.addEventListener('visibilitychange', checkForUpdates)
    load().catch(() => {
      // A missing update must never block offline reading or erase local OCR.
    })
    return () => {
      cancelled = true
      window.removeEventListener('online', checkForUpdates)
      document.removeEventListener('visibilitychange', checkForUpdates)
    }
  }, [book, pageCount, pdfFile])

  async function repairPage(index, file) {
    if (!file || !pages || pages[index]?.width) return
    const page = readRepair(JSON.parse(await file.text()), book.id, pages.length, index)
    await saveOcrRepair(book.id, pages.length, index, page)
    setPages(current => current.map((value, i) => i === index && !value?.width ? page : value))
  }

  return { ocrPages: pages, repairPage }
}

export function useBookReader(book, pageIndex, pdfFile, landscape) {
  const pdf = usePdf(book, pdfFile)
  const needsPdf = book.storedAs === 'pdf' && !pdf.doc
  const pageCount = pdf.doc?.numPages ?? book.pageCount
  const { ocrPages, repairPage } = useOcr(book, needsPdf ? null : pageCount, pdfFile)
  const [spread, setSpread] = useState(null)

  useEffect(() => {
    if (needsPdf || pageIndex < 0 || pageIndex >= pageCount) return
    let cancelled = false
    const image = (i) => pdf.doc ? renderPdfPage(pdf.doc, i) : getPage(book.id, i)

    async function render() {
      const facing = landscape && pageIndex + 1 < pageCount
      const [right, left] = await Promise.all([
        image(pageIndex).catch(() => null),
        facing ? image(pageIndex + 1).catch(() => null) : null,
      ])
      if (cancelled) return
      const error = !right || (facing && !left) ? 'Could not render this page.' : null
      setSpread({ book, pageIndex, right, left, error })
      if (pdf.doc && pageIndex === 0 && right) savePage(book.id, 0, right).catch(() => {})
    }
    render()
    return () => { cancelled = true }
  }, [book, needsPdf, pdf.doc, pageIndex, pageCount, landscape])

  // Rapid navigation can finish an old render after the next page is shown.
  // Never expose a new page's tap targets over the previous page's image.
  const current = spread?.book === book && spread.pageIndex === pageIndex ? spread : null
  return {
    rightImage: current?.right,
    leftImage: current?.left,
    rightOcr: current?.right ? ocrPages?.[pageIndex] : null,
    leftOcr: current?.left ? ocrPages?.[pageIndex + 1] : null,
    ocrPages, repairPage,
    pageCount,
    needsPdf,
    pdfMismatch: !!pdf.doc && pageCount !== (ocrPages?.length ?? book.pageCount),
    pdfLoading: pdf.loading,
    pdfError: pdf.error,
    warning: current?.error ?? pdf.warning,
  }
}
