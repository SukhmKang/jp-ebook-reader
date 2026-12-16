const R2_PUBLIC_URL = import.meta.env?.VITE_R2_PUBLIC_URL?.replace(/\/$/, '')

function stripOcr(raw) {
  return raw.pages.map((page, index) => {
    if (page === null) return { width: 0, height: 0, full_text: '', blocks: [] }
    if (!(page.width > 0 && page.height > 0) || typeof page.full_text !== 'string' ||
        !Array.isArray(page.blocks) || (page.page_index != null && page.page_index !== index)) {
      throw new Error(`Invalid OCR data for page ${index + 1}.`)
    }
    return {
      width: page.width,
      height: page.height,
      full_text: page.full_text,
      blocks: page.blocks.map((block) => ({
        paragraphs: block.paragraphs.map((para) => ({
          text: para.text,
          words: para.words.map((word) => ({
            text: word.text,
            bounding_box: word.bounding_box,
            sense_ranking: word.sense_ranking ?? null,
          })),
        })),
      })),
    }
  })
}

export function parseOcrJson(filename, raw) {
  const ocrRevision = raw?.ocr_revision ?? 0
  if (!Array.isArray(raw?.pages) || !raw.pages.length ||
      (raw.filename != null && raw.filename !== filename) ||
      (raw.page_count != null && raw.page_count !== raw.pages.length) ||
      !Number.isSafeInteger(ocrRevision) || ocrRevision < 0) {
    throw new Error('Incomplete or mismatched OCR file.')
  }
  return { pages: stripOcr(raw), senseReranker: raw.sense_reranker ?? null, ocrRevision }
}

export async function fetchOcrJson(filename, modifiedSince = 0, base = R2_PUBLIC_URL) {
  if (!base) throw new Error('VITE_R2_PUBLIC_URL is not set')
  const url = `${base}/${encodeURIComponent(filename)}.json`
  // R2 allows cross-origin GET but not HEAD. One byte gives us Last-Modified
  // without fetching a ~90 MB file or requiring a CORS preflight.
  if (modifiedSince) {
    const meta = await fetch(url, { headers: { Range: 'bytes=0-0' }, cache: 'no-store' })
    // If a proxy ignored Range, stop the response at the headers.
    await meta.body?.cancel()
    const lastModified = Date.parse(meta.headers.get('last-modified'))
    if (!meta.ok || !Number.isFinite(lastModified)) throw new Error('Could not check for OCR updates.')
    if (lastModified <= modifiedSince) return null
  }
  const res = await fetch(url, { cache: 'no-store' })
  if (!res.ok) throw new Error(`OCR data not found for "${filename}". Run the pipeline first.`)
  const ocrModifiedAt = Date.parse(res.headers.get('last-modified')) || null
  return { ...parseOcrJson(filename, await res.json()), ocrModifiedAt }
}
