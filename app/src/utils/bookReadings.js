// Older prose OCR sometimes puts furigana in a separate tiny column.
// Only reuse an unambiguous reading seen beside the same kanji on more
// than one page of this book. Never insert the kana into the body text.
const cache = new WeakMap()

function adjacentBase(row, words, height) {
  const a = row.words?.[0]?.bounding_box
  const b = row.words?.at(-1)?.bounding_box
  if (!a || !b || a.w > height * 0.016 || Math.abs(a.x - b.x) > a.w * 0.3) return null
  const aligned = words.filter(word => {
    const box = word.bounding_box
    if (!box || box.w < a.w * 1.6 || box.w > a.w * 3.2) return false
    const gap = a.x - box.x - box.w
    const y = box.y + box.h / 2
    return gap > -a.w * 0.3 && gap < a.w * 0.85 &&
      y > a.y - box.w * 0.25 && y < b.y + b.h + box.w * 0.25
  }).sort((l, r) => l.bounding_box.y - r.bounding_box.y)
  const base = aligned.map(w => w.text).join('')
  if (!/^[\p{Script=Han}々]{2,4}$/u.test(base)) return null
  const first = aligned[0].bounding_box
  const last = aligned.at(-1).bounding_box
  return Math.abs(first.y + last.y + last.h - a.y - b.y - b.h) <= first.w * 0.6 ? base : null
}

export function bookReadings(pages) {
  if (!pages?.length) return null
  if (cache.has(pages)) return cache.get(pages)
  const evidence = new Map()
  for (const page of pages) {
    if (!page?.blocks || page.blocks.some(b => b.manga)) continue
    const rows = page.blocks.flatMap(b => b.paragraphs ?? [])
    let words
    for (const row of rows) {
      if (!/^[ぁ-ゖー]{2,8}$/u.test(row.text)) continue
      words ??= rows.flatMap(p => p.words ?? [])
      const base = adjacentBase(row, words, page.height)
      if (!base) continue
      const prior = evidence.get(base)
      if (!prior) evidence.set(base, { text: row.text, page, repeated: false })
      else if (prior.text !== row.text) prior.text = null
      else if (prior.page !== page) prior.repeated = true
    }
  }
  const readings = new Map()
  for (const [base, e] of evidence) {
    if (e.repeated && e.text) readings.set(base, e.text)
  }
  cache.set(pages, readings)
  return readings
}
