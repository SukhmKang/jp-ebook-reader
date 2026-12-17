// node scripts/audit_manga.js path/to/candidate/book.json [...]
//
// Test hit routing in reader coordinates. Checking a supplied box cannot
// verify that the box itself is centered over the printed character.
import { readFileSync } from 'node:fs'
import { hitTest, pageTargets } from '../src/utils/ocrTap.js'
import { parseOcrJson } from '../src/utils/r2.js'

const files = process.argv.slice(2)
if (!files.length) throw new Error('Supply candidate JSON files')
const totals = {}
const books = new Map()
const examples = { bodyCenters: [], rubyCenters: [], rubyGrid: [] }
const fractions = [0.15, 0.50, 0.85]
function increment(row, field) {
  row[field] = (row[field] ?? 0) + 1
}

for (const file of files) {
  const book = JSON.parse(readFileSync(file, 'utf8'))
  const { pages } = parseOcrJson(book.filename, book)
  for (const [idx, page] of pages.entries()) auditPage(book.filename, idx + 1, page)
}

function auditPage(book, number, page) {
  const targets = pageTargets(page)
  const scale = 300 / page.height
  if (!books.has(book)) books.set(book, {})
  const counts = books.get(book)
  for (const stats of [totals, counts]) increment(stats, 'pages')

  function check(kind, target, start, end, fx, fy, glyph) {
    const box = (target.annotation ?? target.word).bounding_box
    const x = box.x + fx * box.w
    const y = box.y + fy * box.h
    const tap = hitTest(targets, x, y, scale, scale)
    // Body centers must resolve to that precise UTF-16 character. The
    // lookup code redirects every character of a group ruby to its base.
    const ok = tap?.words === target.words && tap.hitOffset >= start && tap.hitOffset < end
    for (const stats of [totals, counts]) {
      increment(stats, kind)
      if (!ok) increment(stats, kind + 'Misses')
    }
    if (!ok && examples[kind].length < 10) {
      examples[kind].push({ book, page: number, glyph, x: Math.round(x), y: Math.round(y),
        expected: start, actual: tap?.hitOffset ?? null, differentParagraph: tap?.words !== target.words,
        hit: tap ? Array.from(tap.paraText.slice(tap.hitOffset))[0] : null })
    }
  }

  for (const target of targets) {
    const { word, annotation, charOffset } = target
    if (annotation) {
      const { start, end, base } = annotation
      check('rubyCenters', target, start, end, 0.5, 0.5, base)
      for (const x of fractions) for (const y of fractions) {
        check('rubyGrid', target, start, end, x, y, base)
      }
      continue
    }
    const chars = Array.from(word.text)
    const vertical = word.bounding_box.h > word.bounding_box.w
    let offset = charOffset
    for (const [i, ch] of chars.entries()) {
      if (/[\p{L}\p{N}]/u.test(ch)) {
        const f = (i + 0.5) / chars.length
        check('bodyCenters', target, offset, offset + 1, vertical ? 0.5 : f, vertical ? f : 0.5, ch)
      }
      offset += ch.length
    }
  }
}

function summary(row) {
  const stats = { pages: row.pages }
  for (const kind of Object.keys(examples)) {
    const total = row[kind] ?? 0
    const missed = row[kind + 'Misses'] ?? 0
    stats[kind] = { correct: total - missed, total, missed }
  }
  return stats
}
const report = { ...summary(totals), examples }
if (books.size > 1) {
  report.books = Object.fromEntries([...books].map(([book, row]) => [book, summary(row)]))
}
console.log(JSON.stringify(report, null, 2))
