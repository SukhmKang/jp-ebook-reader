import { readingParagraphs } from './ocrTap.js'
import { explanationContext } from './explanationContext.js'

// Keep the explanation's reading order separate from paragraph offsets used
// for dictionary lookup, saved Jev decisions and the offline reading trial.
const layouts = new WeakMap()
const japanese = /[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}]/u
const heading = /^(?:第[一二三四五六七八九十百千〇零\d０-９]+[章部節話]|[＊*◆◇●○■□※\s―─]+|はじめに|あとがき|序章|終章)$/
const date = /^(?:[\d０-９]+年)?[\d０-９]+月[\d０-９]+日(?:[（(][月火水木金土日][)）])?$/
const center = box => box.x + box.w / 2

function verticalWidth(rows, height) {
  const widths = []
  let down = 0
  let pairs = 0
  for (const { words } of rows) {
    let last
    for (const { word } of words) {
      const box = word.bounding_box
      if (!box) continue
      if (japanese.test(word.text)) widths.push(box.w)
      if (last) {
        pairs++
        if (Math.abs(center(box) - center(last)) < box.w * 0.6 && box.y > last.y) down++
      }
      last = box
    }
  }
  if (widths.length < 16 || down < 8 || down < pairs * 0.65) return 0
  const width = widths.sort((a, b) => a - b)[Math.floor(widths.length / 2)]
  return width < height / 12 ? width : 0
}

// Older exports sometimes put a short dialogue column before the prose
// printed to its right. Only move whole, clearly separated vertical runs.
// Overlapping ranges (including two snippets of one column) stay together.
function orderColumns(rows, width) {
  const sorted = [...rows].sort((a, b) => b.right - a.right)
  const ordered = []
  let group = []
  let edge = Infinity
  for (const row of sorted) {
    if (row.right < edge - width && group.length) {
      ordered.push(...group.sort((a, b) => a.order - b.order))
      group = []
    }
    group.push(row)
    edge = Math.min(edge, row.left)
  }
  return ordered.concat(group.sort((a, b) => a.order - b.order))
}

function pageRows(page) {
  if (!page?.blocks?.length) return []
  if (layouts.has(page)) return layouts.get(page)
  const paragraphs = readingParagraphs(page)
  const manga = page.blocks.some(b => b.manga)
  const width = manga ? 0 : verticalWidth(paragraphs, page.height)
  const rows = []
  for (const { words, text } of paragraphs) {
    if (!text.trim()) continue
    const boxes = words.map(w => w.word.bounding_box).filter(Boolean)
    let first = boxes[0]
    const last = boxes.at(-1)
    let skip = 0
    if (!manga) {
      if (/^LOADING\.*$/i.test(text.trim())) continue
      // Horizontal running titles, page numbers and stray readings in
      // legacy OCR. A date or number in the body must survive.
      if (first && text.length <= 48 &&
          boxes.every(b => b.y + b.h <= page.height * 0.035)) continue
      if (/^[\d０-９]{1,4}$/.test(text) && (!first ||
          first.y < page.height * 0.03 || first.y > page.height * 0.95)) continue
      if (width && first && /^[ぁ-ゖァ-ヺー]{1,16}$/u.test(text) &&
          boxes.every(b => b.w < width * 0.65)) continue
      // A tiny horizontal strip that cuts across several vertical columns
      // at the margin cannot be the start or end of the next sentence.
      if (width && first && text.length <= 4 &&
          (first.w > width * 1.8 || center(last) > center(first) + width) &&
          (boxes.every(b => b.y + b.h < page.height * 0.08) ||
           boxes.every(b => b.y > page.height * 0.90))) continue
      // A page number can also be in the same OCR paragraph as the first
      // sentence. Remove its box only from this view and rebase the tap.
      if (boxes.length > 1 && first.y + first.h < page.height * 0.035 &&
          boxes[1].y >= page.height * 0.035 && /^[\d０-９]{1,4}$/.test(words[0].word.text)) {
        skip = words[1].charOffset
        boxes.shift()
        first = boxes[0]
      }
    }
    const xs = boxes.map(center)
    rows.push({
      text: text.slice(skip), skip, order: rows.length,
      block: words[0]?.blockIndex, paragraph: words[0]?.paragraphIndex,
      manga, height: page.height, width, first, last,
      left: Math.min(...xs), right: Math.max(...xs),
    })
  }
  const result = width && rows.every(row => row.first) ? orderColumns(rows, width) : rows
  layouts.set(page, result)
  return result
}

function connects(a, b, nextPage) {
  if (a.manga || b.manga) return false
  const left = a.text.trim()
  const right = b.text.trim()
  if (heading.test(left) || heading.test(right) || date.test(left) || date.test(right) ||
      /[。！？!?】]$/u.test(left) || (/[」』]$/.test(left) && !/^(?:と|って)/.test(right)) ||
      /^[「『【]/u.test(right)) return false
  if (a.last && (a.width || nextPage) && a.last.y + a.last.h < a.height * 0.83) return false
  if (b.first && (b.width || nextPage) && b.first.y > b.height * 0.16) return false
  if (nextPage) return true
  if (!a.width || !b.width || !a.last || !b.first) return /[、，,]$/.test(left)
  const step = center(a.last) - center(b.first)
  return step > a.width && step < a.width * 2.8
}

function readingWindow(pages, index, tap) {
  const origin = tap.words?.[0]
  const rows = pageRows(pages?.[index])
  const anchor = origin && rows.find(row => row.block === origin.blockIndex &&
    row.paragraph === origin.paragraphIndex && row.text === tap.paraText.slice(row.skip))
  // A detached annotation, missing page or stale tap must never select a
  // different occurrence by matching its spelling elsewhere.
  if (!anchor) return { units: [tap.paraText], selected: 0, offset: 0, skip: 0 }

  let from = index
  let size = 0
  while (from > 0 && index - from < 12 && size < 3600) {
    const previous = pageRows(pages[from - 1])
    if (!previous.length) break
    size += previous.reduce((sum, r) => sum + r.text.length, 0)
    from--
  }

  // Keep paragraph boundaries independent of sentence punctuation. A bubble
  // can contain multiple OCR rows, and one paragraph may cross a page break.
  const units = []
  let selected = -1
  let offset = 0
  let previous
  outer: for (let i = from; i <= index + 2; i++) {
    const current = i === index ? rows : pageRows(pages[i])
    if (!current.length) break
    for (const row of current) {
      const firstOnPage = row === current[0]
      const sameBubble = row.manga && !firstOnPage && row.block === previous?.block
      const joins = previous && connects(previous, row, firstOnPage)
      if (!row.manga && (heading.test(row.text.trim()) || date.test(row.text.trim()))) {
        if (selected >= 0) break outer
        units.length = 0
        if (row !== anchor) {
          previous = undefined
          continue
        }
      }
      if (selected >= 0 && row.manga !== anchor.manga) break outer
      if (sameBubble) units[units.length - 1] += '\n'
      else if (!joins) {
        if (selected >= 0 && units.length - selected > (anchor.manga ? 6 : 3)) break outer
        units.push('')
      }
      if (row === anchor) {
        selected = units.length - 1
        offset = units[selected].length - row.skip
      }
      units[units.length - 1] += row.text
      previous = row
    }
  }
  return { units, selected, offset, skip: anchor.skip, manga: anchor.manga }
}

// Treat the final quote and its attribution as one sentence (「誰？」と聞いた。).
// Use the selected interval rather than the first matching word in the sentence.
function sentence(text, start, end) {
  let from = 0
  let to = text.length
  for (const m of text.matchAll(/\n|[。！？!?]+[」』）】”]*|[」』](?=[「『])/gu)) {
    const boundary = m.index + m[0].length
    if (/[」』）】”]$/u.test(m[0]) && /^[とっはがをでにのも]/u.test(text[boundary])) continue
    if (boundary <= start) from = boundary
    else if (boundary >= end) {
      to = boundary
      break
    }
  }
  while (from < start && /\s/.test(text[from])) from++
  while (to > end && /\s/.test(text[to - 1])) to--
  return { from, to }
}

export function createExplanationSelector(pages, index, tap) {
  let passage
  return (start, span) => {
    if (!span?.trim() || !Number.isSafeInteger(start) || start < 0 ||
        !tap.paraText?.startsWith(span, start)) return null
    passage ??= readingWindow(pages, index, tap)
    const { units, selected, offset, skip, manga } = passage
    const text = units[selected]
    if (start < skip) return null
    const a = offset + start
    const b = a + span.length
    if (a < 0 || text.slice(a, b) !== span) return null
    const { from, to } = manga ? { from: 0, to: text.length } : sentence(text, a, b)
    const paraText = text.slice(from, to)
    if (paraText.length > 8000) return null
    const focus = { start: a - from, end: b - from, text: span }
    const readings = (tap.ruby ?? []).filter(r =>
      r.confidence >= 0.9 && r.text.length <= 128 && r.end > start && r.start < start + span.length &&
      r.start + offset >= from && r.end + offset <= to
    ).slice(0, 32).map(r => ({
      start: r.start + offset - from, end: r.end + offset - from, base: r.base, text: r.text,
    }))
    if (readings.length) focus.readings = readings
    const context = explanationContext(
      [...units.slice(0, selected), text.slice(0, from)],
      [text.slice(to), ...units.slice(selected + 1)],
      manga,
    )
    return { paraText, focus, ...context }
  }
}
