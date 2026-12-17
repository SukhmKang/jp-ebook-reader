// Ruby is page-local OCR evidence. It must never enter the searchable text
// or shift a dictionary address. Offsets refer to UTF-16 paragraph text.
const kana = /^[\p{Script=Hiragana}\p{Script=Katakana}ー]+$/u
const highConfidence = 0.90

export function validatedRuby(para, page) {
  if (!Array.isArray(para.ruby) || typeof para.text !== 'string' ||
      para.words.map(w => w.text).join('') !== para.text) return null
  // Detection order may follow page geometry instead of text offsets.
  const ruby = para.ruby.slice().sort((a, b) => a?.start - b?.start)
  let previousEnd = 0
  for (const item of ruby) {
    const { start, end, base, text, confidence, bounding_box: box } = item ?? {}
    if (!Number.isSafeInteger(start) || !Number.isSafeInteger(end) ||
        start < previousEnd || end <= start || end > para.text.length ||
        para.text.slice(start, end) !== base || /[\ud800-\udfff]/u.test(base) ||
        typeof text !== 'string' || !kana.test(text.normalize('NFKC')) ||
        !Number.isFinite(confidence) || confidence < 0 || confidence > 1 ||
        !box || ![box.x, box.y, box.w, box.h].every(Number.isFinite) ||
        box.x < 0 || box.y < 0 || box.w <= 0 || box.h <= 0 ||
        box.x + box.w > page.width || box.y + box.h > page.height) return null
    previousEnd = end
  }
  return ruby
}

// Compose the *surface* reading, keeping any okurigana. A printed reading
// may cover several kanji or just part of the selected span. Never guess
// which syllables apply to a fraction of a ruby or to an unannotated kanji.
export function printedReading(ruby, offset, span) {
  if (!ruby?.length) return null
  let cursor = 0
  let reading = ''
  for (const item of ruby) {
    if (item.end <= offset) continue
    if (item.start >= offset + span.length) break
    const start = item.start - offset
    const end = item.end - offset
    if (item.confidence < highConfidence || start < cursor || end > span.length ||
        span.slice(start, end) !== item.base) return null
    reading += span.slice(cursor, start) + item.text
    cursor = end
  }
  if (!cursor) return null
  reading += span.slice(cursor)
  return kana.test(reading.normalize('NFKC')) ? reading : null
}
