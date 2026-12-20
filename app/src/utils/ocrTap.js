import { linkColumns, lookupBreaks } from './ocrFlow.js'
import { validatedRuby } from './furigana.js'

// OCR boxes can contain several words, or just part of a word. Keep offsets in
// UTF-16 for JS slicing, and never split a supplementary character at a tap.
export function paragraphWords(paragraph) {
  let cursor = 0
  return (paragraph.words ?? []).map((word) => {
    const found = paragraph.text.indexOf(word.text, cursor)
    const charOffset = found < 0 ? cursor : found
    cursor = charOffset + word.text.length
    return { word, charOffset }
  })
}

// Share a reading-order text view across hit testing, the corpus audit and
// scoring. Retain the original word addresses for storing model results.
export function readingParagraphs(page) {
  const links = linkColumns(page)
  const paragraphs = []
  for (const [blockIndex, block] of (page?.blocks ?? []).entries()) {
    let previous
    for (const [paragraphIndex, para] of (block.paragraphs ?? []).entries()) {
      if (!para.text) continue
      if (links.get(previous) !== para) paragraphs.push({ text: '', words: [] })
      const row = paragraphs.at(-1)
      if (para.ruby?.length) {
        row.ruby ??= []
        for (const item of validatedRuby(para, page) ?? []) {
          row.ruby.push({ ...item, start: row.text.length + item.start, end: row.text.length + item.end })
        }
      }
      for (const [wordIndex, { word, charOffset }] of paragraphWords(para).entries()) {
        row.words.push({
          word, charOffset: row.text.length + charOffset, blockIndex, paragraphIndex, wordIndex,
        })
      }
      row.text += para.text
      previous = para
    }
  }
  // Extra context may cross a line/paragraph boundary, never a separate
  // block or page. It must not change tokenization or tap coordinates.
  for (let i = 0; i < paragraphs.length; i++) {
    const { words } = paragraphs[i]
    if (!words.length) continue
    const prev = paragraphs[i - 1]
    const next = paragraphs[i + 1]
    const block = words[0].blockIndex
    if (prev?.words.at(-1)?.blockIndex === block) words[0].before = prev.text
    if (next?.words[0]?.blockIndex === block) words.at(-1).after = next.text
  }
  return paragraphs
}

// Vision can emit a partial column as a second paragraph, sometimes with
// different word boundaries. Require the same text at the same positions,
// including any boxes that overlap only part of a longer word.
function covers(full, fragment, from = 0) {
  if (fragment.ruby?.length || fragment.words.length - from < 3) return false
  const first = fragment.words[from].word.bounding_box
  const last = fragment.words.at(-1).word.bounding_box
  if (!first || !last || last.y - first.y <= first.w * 2 || Math.abs(first.x - last.x) >= first.w) return false
  const base = fragment.words[from].charOffset
  const text = fragment.text.slice(base)
  const start = full.text.indexOf(text)
  if (start < 0 || start !== full.text.lastIndexOf(text) ||
      !/[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}]/u.test(text)) return false
  return fragment.words.slice(from).every(({ word, charOffset }) => {
    const a = word.bounding_box
    if (!a || !fragment.text.startsWith(word.text, charOffset)) return false
    const offset = start + charOffset - base
    let area = 0
    for (const item of full.words) {
      if (item.charOffset >= offset + word.text.length) break
      if (item.charOffset + item.word.text.length <= offset) continue
      const b = item.word.bounding_box
      if (!b || !full.text.startsWith(item.word.text, item.charOffset)) return false
      const width = Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x)
      const height = Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y)
      if (width > 0 && height > 0) area += width * height
    }
    return area > a.w * a.h * 0.55
  })
}

function duplicateColumns(rows) {
  const copies = new Map()
  const kept = []
  for (const row of [...rows].sort((a, b) => b.text.length - a.text.length)) {
    const full = kept.find(other => covers(other, row))
    if (full) copies.set(row, full)
    else kept.push(row)
  }
  return copies
}

// Occasionally a completed paragraph includes a second scan of the tail
// of the next column. Clip only at a physical wrap after a full stop.
function trimRepeatedTail(row, next) {
  if (!next || !row.text.endsWith('。') || !next.text.endsWith('。')) return row
  const i = row.words.findLastIndex(({ word }, index) => {
    const a = row.words[index - 1]?.word.bounding_box
    const b = word.bounding_box
    return a && b && a.x > b.x + b.w && a.y > b.y
  })
  if (i < 1 || !row.words[i - 1].word.text.endsWith('。') || !covers(next, row, i)) return row
  return {
    text: row.text.slice(0, row.words[i].charOffset), words: row.words.slice(0, i),
    parts: [{ ...row, start: 0 }],
  }
}

// Keep both views. The popup and explanation need a continuous text range,
// but ordinary lookups still use the exact paragraph that Jev saw.
export function lookupParagraphs(page) {
  const raw = readingParagraphs(page)
  if (page?.blocks?.some(b => b.manga)) return raw
  const breaks = lookupBreaks(page, raw)
  const copies = duplicateColumns(raw)
  const rows = copies.size ? raw.filter(row => !copies.has(row)) : raw
  // A valid wrap may point into a partial copy. Follow the same printed
  // boundary on the surviving column, never a new neighbor across a gap.
  const links = new Map()
  for (const i of breaks) {
    const before = copies.get(raw[i - 1]) ?? raw[i - 1]
    const after = copies.get(raw[i]) ?? raw[i]
    if (before.text.endsWith(raw[i - 1].text) && after.text.startsWith(raw[i].text)) links.set(after, before)
  }
  const result = []
  for (const [i, row] of rows.entries()) {
    if (!i || links.get(row) !== rows[i - 1]) {
      result.push(trimRepeatedTail(row, rows[i + 1]))
      continue
    }
    const previous = result.at(-1)
    const start = previous.text.length
    result[result.length - 1] = {
      text: previous.text + row.text,
      words: [...previous.words, ...row.words.map(w => ({ ...w, charOffset: start + w.charOffset }))],
      ruby: [...(previous.ruby ?? []), ...(row.ruby ?? []).map(r => ({ ...r, start: start + r.start, end: start + r.end }))],
      parts: [...(previous.parts ?? [{ ...previous, start: 0 }]), { ...row, start }],
    }
  }
  return result
}

export function pageTargets(page) {
  if (!page?.width || !page.height) return []
  const targets = []
  for (const { words, text: paraText, ruby, parts } of lookupParagraphs(page)) {
    for (const { word, charOffset } of words) {
      const box = word.bounding_box
      if (!word.text || !(box?.w > 0 && box.h > 0)) continue
      targets.push({ word, charOffset, words, paraText, ruby, parts })
    }
    // A ruby box is another way to tap the original word. It is never a
    // separate word and has no saved sense or paragraph offset of its own.
    for (const annotation of ruby ?? []) {
      const origin = words.findLast(w => w.charOffset <= annotation.start)
      if (!origin || annotation.start >= origin.charOffset + origin.word.text.length) continue
      targets.push({ ...origin, words, paraText, ruby, parts, annotation })
    }
  }
  return targets
}

// Resolve against original boxes first. Padding individual DOM elements made
// the last word in paint order win overlapping taps, especially on phones.
export function hitTest(targets, x, y, scaleX, scaleY) {
  let best = null
  let distance = Infinity
  let centerDistance = Infinity
  for (const target of targets) {
    const box = target.annotation?.bounding_box ?? target.word.bounding_box
    const dx = Math.abs(x - box.x - box.w / 2)
    const dy = Math.abs(y - box.y - box.h / 2)
    const gapX = Math.max(0, dx - box.w / 2) * scaleX
    const gapY = Math.max(0, dy - box.h / 2) * scaleY
    if (gapX > 4 || gapY > 4) continue
    const gap = gapX ** 2 + gapY ** 2
    // Never extend a tiny ruby box into the next line. Printed body text
    // wins overlaps, even if its center is farther away than the ruby's.
    if (target.annotation && gap > 0) continue
    const center = (dx * scaleX) ** 2 + (dy * scaleY) ** 2
    const closer = !!target.annotation === !!best?.annotation ? center < centerDistance : !target.annotation
    if (gap < distance || (gap === distance && closer)) {
      best = target
      distance = gap
      centerDistance = center
    }
  }
  if (!best) return null
  const { word, charOffset, words, paraText, ruby, annotation } = best
  const box = word.bounding_box
  const fraction = box.h > box.w ? (y - box.y) / box.h : (x - box.x) / box.w
  const chars = Array.from(word.text)
  const index = Math.min(chars.length - 1, Math.max(0, Math.floor(fraction * chars.length)))
  return {
    text: word.text,
    paraText,
    charOffset,
    hitOffset: annotation?.start ?? charOffset + chars.slice(0, index).join('').length,
    senseRanking: word.sense_ranking,
    parts: best.parts,
    words,
    ruby,
  }
}
