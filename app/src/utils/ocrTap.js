import { linkColumns } from './ocrFlow.js'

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
      for (const [wordIndex, { word, charOffset }] of paragraphWords(para).entries()) {
        row.words.push({
          word, charOffset: row.text.length + charOffset, blockIndex, paragraphIndex, wordIndex,
        })
      }
      row.text += para.text
      previous = para
    }
  }
  return paragraphs
}

export function pageTargets(page) {
  if (!page?.width || !page.height) return []
  const targets = []
  for (const { words, text: paraText } of readingParagraphs(page)) {
    for (const { word, charOffset } of words) {
      const box = word.bounding_box
      if (!word.text || !(box?.w > 0 && box.h > 0)) continue
      targets.push({ word, charOffset, words, paraText })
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
    const box = target.word.bounding_box
    const dx = Math.abs(x - box.x - box.w / 2)
    const dy = Math.abs(y - box.y - box.h / 2)
    const gapX = Math.max(0, dx - box.w / 2) * scaleX
    const gapY = Math.max(0, dy - box.h / 2) * scaleY
    if (gapX > 4 || gapY > 4) continue
    const gap = gapX ** 2 + gapY ** 2
    const center = (dx * scaleX) ** 2 + (dy * scaleY) ** 2
    if (gap < distance || (gap === distance && center < centerDistance)) {
      best = target
      distance = gap
      centerDistance = center
    }
  }
  if (!best) return null
  const { word, charOffset, words, paraText } = best
  const box = word.bounding_box
  const fraction = box.h > box.w ? (y - box.y) / box.h : (x - box.x) / box.w
  const chars = Array.from(word.text)
  const index = Math.min(chars.length - 1, Math.max(0, Math.floor(fraction * chars.length)))
  return {
    text: word.text,
    paraText,
    charOffset,
    hitOffset: charOffset + chars.slice(0, index).join('').length,
    senseRanking: word.sense_ranking,
    words,
  }
}
