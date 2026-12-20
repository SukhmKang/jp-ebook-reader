import { useCallback, useEffect, useRef, useState } from 'react'
import { useBookReader } from '../hooks/useBook'
import { useOrientation } from '../hooks/useOrientation'
import { useKuromoji } from '../hooks/useKuromoji'
import PageSpread from './PageSpread'
import DictPopup from './DictPopup'
import SearchPanel from './SearchPanel'
import ImageExplainPopup from './ImageExplainPopup'
import {
  nextPageIndex,
  normalizeSpreadStart,
  previousPageIndex,
  spreadState,
} from '../utils/spreadPagination'
import { missingPage } from '../utils/ocrRepair'
import { createExplanationSelector } from '../utils/explanationPassage'
import { imageStoryContext } from '../utils/imageStoryContext'
import { bookReadings } from '../utils/bookReadings'

function getProgress(bookId) {
  try {
    const value = Number(localStorage.getItem(`progress:${bookId}`))
    return Number.isSafeInteger(value) && value >= 0 ? value : 0
  } catch { return 0 }
}
function saveProgress(bookId, page) {
  try { localStorage.setItem(`progress:${bookId}`, page) } catch { /* storage unavailable */ }
}

export default function Reader({ book, onBack }) {
  const [pageIndex, setPageIndex] = useState(() => getProgress(book.id))
  const [popup, setPopup] = useState(null)
  const [imageExplanation, setImageExplanation] = useState(null)
  const [imageSelectMode, setImageSelectMode] = useState(false)
  const [showSearch, setShowSearch] = useState(false)
  const [editingPage, setEditingPage] = useState(false)
  const [pageInput, setPageInput] = useState('')
  const [pdfFile, setPdfFile] = useState(null)
  const pageInputRef = useRef(null)
  const pdfInputRef = useRef(null)
  const landscape = useOrientation()
  useKuromoji() // Start loading tokenizer data before the first tap.
  const {
    rightImage, leftImage, rightOcr, leftOcr, ocrPages, repairPage,
    pageCount: totalPages, needsPdf, pdfLoading, pdfError, pdfMismatch, warning,
  } = useBookReader(book, pageIndex, pdfFile, landscape)
  // Clamp restored progress against the actual PDF, including after a
  // re-import. Landscape spreads always begin on a right-hand page.
  const clamped = Math.min(pageIndex, Math.max(0, totalPages - 1))
  const visible = landscape ? normalizeSpreadStart(clamped) : clamped
  if (!needsPdf && visible !== pageIndex) setPageIndex(visible)

  const { singlePage, lastVisiblePage, canGoForward } = spreadState(
    pageIndex,
    totalPages,
    landscape,
  )
  const missing = !needsPdf && !pdfMismatch ? missingPage(ocrPages, pageIndex, lastVisiblePage) : null

  const pageDisplay = `${pageIndex + 1}${lastVisiblePage > pageIndex ? `–${lastVisiblePage + 1}` : ''} / ${totalPages}`

  useEffect(() => { saveProgress(book.id, pageIndex) }, [book.id, pageIndex])

  const goBack = useCallback(() => {
    setPageIndex((p) => previousPageIndex(p, landscape))
    setPopup(null)
    setImageExplanation(null)
  }, [landscape])

  const goForward = useCallback(() => {
    setPageIndex((p) => nextPageIndex(p, totalPages, landscape))
    setPopup(null)
    setImageExplanation(null)
  }, [landscape, totalPages])

  const jumpTo = useCallback((index) => {
    const clamped = Math.max(0, Math.min(totalPages - 1, index))
    setPageIndex(landscape ? normalizeSpreadStart(clamped) : clamped)
    setPopup(null)
    setImageExplanation(null)
  }, [landscape, totalPages])

  // Keyboard navigation
  useEffect(() => {
    function handleKey(e) {
      if (showSearch || editingPage || needsPdf) return
      const tag = document.activeElement?.tagName
      if (tag === 'INPUT' || tag === 'TEXTAREA') return
      if (e.key === 'ArrowLeft') goForward()   // RTL: left = forward
      if (e.key === 'ArrowRight') goBack()      // RTL: right = back
      if (e.key === 'Escape') {
        setPopup(null)
        setImageExplanation(null)
        setImageSelectMode(false)
      }
      if (e.key === 'f' && (e.metaKey || e.ctrlKey)) {
        e.preventDefault()
        setShowSearch(true)
      }
    }
    window.addEventListener('keydown', handleKey)
    return () => window.removeEventListener('keydown', handleKey)
  }, [goBack, goForward, showSearch, editingPage, needsPdf])

  function handlePageClick() {
    setPageInput(String(pageIndex + 1))
    setEditingPage(true)
    setTimeout(() => pageInputRef.current?.select(), 0)
  }

  function commitPageInput() {
    const n = parseInt(pageInput, 10)
    if (!isNaN(n)) jumpTo(n - 1)
    setEditingPage(false)
  }

  const handleWordTap = useCallback((tap, offset = 0) => {
    // Freeze the tap's own page and OCR revision while the sheet is open.
    // Rotating the device can change both ends of the visible spread.
    const index = pageIndex + offset
    setPopup({
      tap: { ...tap, bookId: book.id, pageNumber: index + 1, bookReadings: bookReadings(ocrPages) },
      getExplanation: createExplanationSelector(ocrPages, index, tap),
    })
  }, [book.id, pageIndex, ocrPages])

  function handlePdfSelect(e) {
    const file = e.target.files?.[0]
    if (file) setPdfFile(file)
    e.target.value = ''
  }

  return (
    <div className="fixed inset-0 bg-black flex flex-col">
      {/* Top bar */}
      <div
        className="flex items-center justify-between px-4 py-2 z-10 border-b"
        style={{ background: 'rgba(21,18,15,0.92)', borderColor: 'var(--ink-line)' }}
      >
        <button
          className="text-sm font-display transition-colors"
          style={{ color: 'var(--paper-dim)' }}
          onClick={onBack}
        >
          ← 図書室
        </button>
        <span className="text-sm truncate max-w-xs font-display" style={{ color: 'var(--paper-dim)' }}>{book.title}</span>
        <div className="flex items-center gap-3">
          <button
            className="text-sm transition-colors"
            style={{ color: 'var(--paper-faint)' }}
            onClick={() => setShowSearch(true)}
            title="Search (⌘F)"
          >
            ⌕
          </button>
          <button
            className="rounded px-2 py-1 text-xs transition-colors"
            style={{
              color: imageSelectMode ? 'var(--paper)' : 'var(--paper-faint)',
              background: imageSelectMode ? 'var(--vermillion-soft)' : 'transparent',
            }}
            onClick={() => setImageSelectMode((active) => !active)}
            title="Explain image region (Shift-drag)"
            aria-pressed={imageSelectMode}
          >
            ▣ <span className="hidden sm:inline">Shift-drag</span>
          </button>
          {editingPage ? (
            <input
              ref={pageInputRef}
              type="number"
              min={1}
              max={totalPages}
              value={pageInput}
              onChange={(e) => setPageInput(e.target.value)}
              onBlur={commitPageInput}
              onKeyDown={(e) => { if (e.key === 'Enter') commitPageInput(); if (e.key === 'Escape') setEditingPage(false) }}
              className="w-20 text-sm text-center rounded-sm px-2 py-0.5 outline-none focus:ring-1"
              style={{ background: 'var(--ink-soft)', color: 'var(--paper)', borderColor: 'var(--vermillion)' }}
            />
          ) : (
            <button
              className="text-sm transition-colors"
              style={{ color: 'var(--paper-faint)' }}
              onClick={handlePageClick}
              title="Click to jump to page"
            >
              {pageDisplay}
            </button>
          )}
        </div>
      </div>

      {/* Page spread */}
      <div className="flex-1 overflow-hidden relative">
        <PageSpread
          rightImage={rightImage}
          leftImage={leftImage}
          rightOcr={rightOcr}
          leftOcr={leftOcr}
          onWordTap={handleWordTap}
          onImageSelect={(imageData, regions) => {
            setPopup(null)
            setImageExplanation({ imageData, context: imageStoryContext(ocrPages, pageIndex, regions) })
            setImageSelectMode(false)
          }}
          selectionMode={imageSelectMode}
          onSwipeLeft={goBack}
          onSwipeRight={goForward}
          singlePage={singlePage}
        />

        <input
          ref={pdfInputRef}
          type="file"
          accept=".pdf"
          className="hidden"
          onChange={handlePdfSelect}
        />
        {(warning || pdfMismatch) && (
          <p role="status" className="absolute inset-x-0 bottom-0 bg-black/80 text-center text-sm text-white">
            {pdfMismatch ? (
              <>PDF and OCR page counts differ. Lookups may be misaligned.{' '}
                <button className="underline" onClick={() => pdfInputRef.current?.click()}>Select PDF</button>
              </>
            ) : warning}
          </p>
        )}

        {/* PDF select overlay */}
        {needsPdf && (
          <div
            className="absolute inset-0 flex flex-col items-center justify-center gap-4 z-20"
            style={{ background: 'rgba(21,18,15,0.97)' }}
          >
            <p className="text-sm font-display" style={{ color: 'var(--paper-dim)' }}>{book.title}</p>
            <p className="text-xs text-center px-8" style={{ color: 'var(--paper-faint)' }}>
              {pdfLoading ? 'Opening PDF…' : pdfError ?? 'Select the PDF file from your Files app to start reading.'}
            </p>
            <button
              hidden={pdfLoading}
              onClick={() => pdfInputRef.current?.click()}
              className="px-6 py-3 rounded-sm border-2 text-sm font-display cursor-pointer transition-all hover:-translate-y-0.5"
              style={{ borderColor: 'var(--vermillion)', color: 'var(--vermillion)', letterSpacing: '0.1em' }}
            >
              Select PDF
            </button>
          </div>
        )}
      </div>

      {/* Bottom nav */}
      <div
        className="flex justify-between items-center px-8 py-2 border-t"
        style={{ background: 'rgba(21,18,15,0.92)', borderColor: 'var(--ink-line)' }}
      >
        <button
          className="px-4 py-1 rounded-sm disabled:opacity-30 transition-colors"
          style={{ color: 'var(--paper-dim)' }}
          onClick={goForward}
          disabled={!canGoForward}
        >
          ←
        </button>
        {missing != null && (
          <label className="cursor-pointer text-xs text-[var(--paper-dim)] underline">
            Load OCR for page {missing + 1}
            <input type="file" className="hidden" accept=".json" onChange={async e => {
              const file = e.target.files?.[0]
              e.target.value = ''
              try { await repairPage(missing, file) }
              catch (err) { window.alert(err.message) }
            }} />
          </label>
        )}
        <button
          className="px-4 py-1 rounded-sm disabled:opacity-30 transition-colors"
          style={{ color: 'var(--paper-dim)' }}
          onClick={goBack}
          disabled={pageIndex === 0}
        >
          →
        </button>
      </div>

      {popup && (
        <DictPopup tap={popup.tap} getExplanation={popup.getExplanation} onClose={() => setPopup(null)} />
      )}

      {imageExplanation && (
        <ImageExplainPopup
          imageData={imageExplanation.imageData}
          context={imageExplanation.context}
          onClose={() => setImageExplanation(null)}
        />
      )}

      {showSearch && (
        <SearchPanel
          pages={ocrPages}
          onJumpTo={jumpTo}
          onClose={() => setShowSearch(false)}
        />
      )}
    </div>
  )
}
