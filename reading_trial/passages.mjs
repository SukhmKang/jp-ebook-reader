// Recover short examples locally. The sync endpoint needs no book text or
// coordinates. One stdin request covers every event for a single book.
import { readFileSync } from 'node:fs'
import { applyOcrCorrections } from '../app/src/utils/ocrCorrections.js'
import { lookupParagraphs } from '../app/src/utils/ocrTap.js'
import { createExplanationSelector } from '../app/src/utils/explanationPassage.js'
import { deinflect } from '../app/src/utils/deinflect.js'

const missing = { text: '', sentence: '', quality: 'missing' }
const ambiguous = { text: '', sentence: '', quality: 'ambiguous' }

function compact(text) {
  // Reserve one unambiguous marker pair for the tapped spelling.
  return text.replaceAll('【', '〔').replaceAll('】', '〕').replace(/\s+/gu, ' ')
}

function excerpt({ paraText, focus, precedingContext = '', followingContext = '' }, limit) {
  const before = compact(paraText.slice(0, focus.start))
  const after = compact(paraText.slice(focus.end))
  const marked = '【' + focus.text + '】'
  const left = Array.from(compact(precedingContext + ' ' + before).trimStart())
  const right = Array.from(compact(after + ' ' + followingContext).trimEnd())
  const budget = limit - Array.from(marked).length
  // Keep the entire focused sentence/bubble when possible. Spend remaining
  // space on the nearest sentences. Count code points, not UTF-16 units.
  const a = Array.from(before).length
  const b = Array.from(after).length
  if (a + b > budget) {
    // Do not make a clipped sentence look like a complete quotation.
    const room = budget - 2
    const n = Math.min(a, Math.max(Math.floor(room / 2), room - b))
    const m = Math.min(b, room - n)
    const prefix = n < a ? '…' + left.slice(-n).join('') : before
    const suffix = m < b ? right.slice(0, m).join('') + '…' : after
    return prefix + marked + suffix
  }
  const preferred = Math.max(a, Math.min(budget - b, Math.floor(budget / 2)))
  const start = Math.min(left.length, Math.max(preferred, budget - right.length))
  const end = budget - start
  let prefix = left.slice(left.length - start).join('')
  let suffix = right.slice(0, end).join('')
  if (left.length > start) {
    const first = prefix.match(/^[^。！？!?]{0,22}[。！？!?]+[」』）”]*/u)
    if (first && prefix.length - first[0].length >= before.length) prefix = prefix.slice(first[0].length)
  }
  if (right.length > end) {
    const last = suffix.match(/[。！？!?]+[」』）”]*(?=[^。！？!?]{0,22}$)/u)
    if (last && last.index >= after.length) suffix = suffix.slice(0, last.index + last[0].length)
  }
  return (prefix + marked + suffix).trim()
}

function find(rows, surface) {
  let match
  for (const row of rows) {
    const start = row.text.indexOf(surface)
    if (start < 0) continue
    // A log entry records a page but not the actual tap position. Guessing
    // first or concatenating alternatives can put the wrong sense on a card.
    if (match || row.text.indexOf(surface, start + 1) >= 0) return ambiguous
    match = { row, start }
  }
  const selected = match?.row.select(match.start, surface)
  if (!selected) return missing
  const { paraText, focus } = selected
  const context = { text: excerpt(selected, 120), sentence: excerpt({ paraText, focus }, 100), quality: 'exact' }
  // A compound can continue in kana where JMdict uses a second kanji.
  // Keep the longest printed ending that yields each possible dictionary form.
  const kana = paraText.slice(focus.end).match(/^[ぁ-ゖー]{2,8}/u)?.[0]
  if (kana && surface.length >= 2) {
    const endings = new Map()
    for (let n = 2; n <= kana.length; n++) {
      const printed = kana.slice(0, n)
      for (const { term } of deinflect(surface + printed)) {
        if (term.startsWith(surface) && term.length >= surface.length + 2) {
          endings.set(term.slice(surface.length), printed)
        }
      }
    }
    context.endings = Array.from(endings)
  }
  return context
}

function passages({ path, book, events }) {
  if (typeof path !== 'string' || !path || typeof book !== 'string' || !book || !Array.isArray(events)) {
    throw new Error('Invalid request')
  }
  const data = JSON.parse(readFileSync(path, 'utf8'))
  if (!Array.isArray(data.pages) || (data.filename && data.filename !== book)) {
    throw new Error('Wrong book')
  }
  const pages = applyOcrCorrections(book, data.pages)
  const cache = new Map()
  const results = Object.create(null)
  for (const { id, page, surface, manual } of events) {
    if (typeof id !== 'string' || !id || id in results) throw new Error('Invalid event ID')
    const index = page - 1
    const manga = !!pages[index]?.blocks?.some(block => block.manga)
    if (!Number.isInteger(page) || !pages[index] || manual ||
        typeof surface !== 'string' || surface.length > 64 || !surface.trim() || /[【】]/u.test(surface)) {
      results[id] = { ...missing, manga }
      continue
    }
    if (!cache.has(index)) {
      const rows = lookupParagraphs(pages[index]).map(({ text, words, ruby }) => ({
        text, select: createExplanationSelector(pages, index, { paraText: text, words, ruby }),
      }))
      cache.set(index, { rows, saved: new Map() })
    }
    const { rows, saved } = cache.get(index)
    if (!saved.has(surface)) saved.set(surface, find(rows, surface))
    results[id] = { ...saved.get(surface), manga }
  }
  return results
}

try {
  const request = JSON.parse(readFileSync(0, 'utf8'))
  process.stdout.write(JSON.stringify(passages(request)))
} catch {
  // Parsing exceptions can include private input, excerpts and filenames.
  console.error('Could not recover reading examples from the supplied book and events.')
  process.exitCode = 1
}
