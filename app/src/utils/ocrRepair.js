import { validatedRuby } from './furigana.js'

// The repair file can be a complete OCR export or a sparse one with nulls
// for pages the device already has. Never replace a populated OCR page.
export function missingPage(pages, start, end) {
  if (!pages?.length) return null
  for (let i = start; i <= end && i < pages.length; i++) {
    if (!pages[i]?.width && !pages[i]?.blocks?.length) return i
  }
  return null
}

export function readRepair(data, bookId, pageCount, index) {
  if (data?.filename !== bookId || data.pages?.length !== pageCount) {
    throw new Error('Choose OCR JSON for this book and edition.')
  }
  const page = data.pages[index]
  const paragraphs = page?.blocks?.flatMap(b => b.paragraphs ?? [])
  if (!(page?.width > 0 && page.height > 0) || !paragraphs?.length ||
      (page.page_index != null && page.page_index !== index) ||
      typeof page.full_text !== 'string' ||
      !paragraphs.every(p => typeof p.text === 'string' && Array.isArray(p.words) &&
        p.words.every(w => typeof w.text === 'string' && w.bounding_box?.w > 0 && w.bounding_box.h > 0) &&
        (p.ruby === undefined || validatedRuby(p, page)))) {
    throw new Error(`No usable OCR for page ${index + 1} in this file.`)
  }
  return page
}
