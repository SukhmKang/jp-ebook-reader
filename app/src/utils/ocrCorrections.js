import { LOOKUP_VERSION } from './senseSelection.js'

// Verified against the page images. Match a phrase on a specific PDF page
// (1-based) since both sides of a recognition error can be real words.
// Keep replacements the same length so the existing word boxes still fit.
const norwegianWood = {
  16: [['ひどくい心と', 'ひどくしんと']],
  30: [['靴も靴も', '靴も鞄も']],
  75: [['直子は青いた', '直子は肯いた']],
  84: [['寮はいいとして', '寮はしんとして']],
  90: [['言って覚めてくれ', '言って賞めてくれ']],
  95: [['食べながら背いた', '食べながら肯いた']],
  100: [['小林縁', '小林緑']],
  105: [['小林縁', '小林緑']],
  155: [['小林縁', '小林緑']],
  172: [
    ['たくさんしかが', 'たくさんしわが'],
    ['ものがしかによって', 'ものがしわによって'],
    ['笑うとしかも一緒', '笑うとしわも一緒'],
    ['するとしかも一緒', 'するとしわも一緒'],
  ],
  216: [['誰も覚めてくれ', '誰も賞めてくれ']],
  226: [['するか、覚めてくれ', 'するか、賞めてくれ']],
  270: [['さしながら青いた', 'さしながら肯いた']],
  322: [['ワタナべ君', 'ワタナベ君']],
  326: [['税務署買って', '税務署員って']],
  385: [['玉を描いた', '玉を撞いた']],
  398: [['大きな革靴が置いて', '大きな革鞄が置いて']],
  400: [['着いて靴をよっこら', '着いて鞄をよっこら']],
  420: [['あたりを脾院', 'あたりを睥睨']],
  469: [['くらい歳とばして', 'くらい蹴とばして']],
  485: [['第十一音', '第十一章']],
}

function sameColumn(a, b) {
  return a && b && Math.abs(a.x - b.x) < Math.min(a.w, b.w) * 0.4
}

function joinWords(words) {
  return words.map((word) => word.text).join('')
}

// A later run can fill a gap in a column. A matching sentence ending at
// another height isn't evidence that the same glyphs were scanned twice.
function alreadyCovered(box, earlier) {
  let covered = 0
  for (const { bounding_box: prev } of earlier) {
    const width = Math.min(box.x + box.w, prev.x + prev.w) - Math.max(box.x, prev.x)
    const height = Math.min(box.y + box.h, prev.y + prev.h) - Math.max(box.y, prev.y)
    if (width > 0 && height > 0) covered += width * height
  }
  return covered > box.w * box.h * 0.4
}

// Vision sometimes scans part of a vertical column twice, even splitting
// words differently the second time. Require both geometric overlap and
// duplicate text. Stop at the original bottom to keep any new continuation.
function repeatedWords(words) {
  const skipped = new Set()
  let start = 0
  for (let i = 1; i < words.length; i++) {
    const last = words[i - 1].bounding_box
    const box = words[i].bounding_box
    if (!sameColumn(last, box)) {
      start = i
      continue
    }
    if (box.y >= last.y) continue
    const top = words[start].bounding_box
    const bottom = last.y + last.h
    const tolerance = box.w * 0.2
    if (sameColumn(top, box) && box.y >= top.y - tolerance && bottom - box.y > box.w * 1.5) {
      let end = i
      while (end < words.length) {
        const next = words[end].bounding_box
        if (!sameColumn(box, next) || next.y + next.h > bottom + tolerance) break
        if (end > i && next.y <= words[end - 1].bounding_box.y) break
        end++
      }
      if (end - i >= 2) {
        const run = words.slice(i, end)
        const earlier = words.slice(start, i)
        const repeated = joinWords(run).replace(/\.{3,}/g, '…')
        if (repeated.length >= 3 && joinWords(earlier).includes(repeated) &&
            run.every(word => alreadyCovered(word.bounding_box, earlier))) {
          for (let j = i; j < end; j++) skipped.add(j)
        }
      }
    }
    start = i
  }
  return skipped
}

function correctPage(page, fixes) {
  if (!page?.blocks?.length) return page
  const edits = new Map()
  let pageOffset = 0

  const blocks = page.blocks.map((block) => {
    const before = edits.size
    const paragraphs = block.paragraphs?.map((para) => {
      const offset = pageOffset
      pageOffset += para.text?.length ?? 0
      if (!para.text || !para.words?.length) return para

      const skipped = repeatedWords(para.words)
      let corrected = para.text
      for (const [from, to] of fixes ?? []) {
        const first = corrected.indexOf(from)
        if (first >= 0 && first === corrected.lastIndexOf(from)) corrected = corrected.replace(from, to)
      }
      if (!skipped.size && corrected === para.text) return para
      if (joinWords(para.words) !== para.text) return para

      const words = []
      let pos = 0
      for (const [i, word] of para.words.entries()) {
        const text = skipped.has(i) ? '' : corrected.slice(pos, pos + word.text.length)
        if (text === word.text) {
          words.push(word)
        } else {
          for (let j = 0; j < word.text.length; j++) edits.set(offset + pos + j, text[j] ?? '')
          // New scores were generated from the same corrected view. The
          // popup checks their passage, position and candidates again.
          if (text) words.push({ ...word, text,
            sense_ranking: word.sense_ranking?.lookupVersion === LOOKUP_VERSION ? word.sense_ranking : null })
        }
        pos += word.text.length
      }
      // A ranked dictionary term can start in an unchanged box and extend
      // into the corrected one, e.g. 革 and 靴 in separate boxes.
      const text = joinWords(words)
      pos = 0
      for (const [i, word] of words.entries()) {
        const target = word.sense_ranking?.target
        if (target && word.sense_ranking.lookupVersion !== LOOKUP_VERSION && !text.startsWith(target, pos)) {
          words[i] = { ...word, sense_ranking: null }
        }
        pos += word.text.length
      }
      const updated = { ...para, words, text }
      if (Array.isArray(para.ruby)) {
        // A repeated run may have been removed *before* an annotation.
        // Discard any reading whose own base was changed by the repair.
        const cuts = [...edits].filter(([i, ch]) => i >= offset && !ch).map(([i]) => i - offset)
        const rebase = n => n - cuts.filter(i => i < n).length
        updated.ruby = para.ruby.map(item => ({
          ...item, start: rebase(item.start), end: rebase(item.end),
        })).filter(item => text.slice(item.start, item.end) === item.base)
      }
      return updated
    })
    if (edits.size === before) return block
    const updated = { ...block, paragraphs }
    if (block.text != null) updated.text = paragraphs.map((p) => p.text).join('')
    return updated
  })

  if (!edits.size) return page
  if (!page.full_text) return { ...page, blocks }
  // Vision inserts spaces and line breaks only in full_text. Apply the same
  // edits by non-whitespace position, preserving all other formatting.
  const original = page.blocks.flatMap((b) => b.paragraphs?.map((p) => p.text) ?? []).join('')
  if (page.full_text.replace(/\s/g, '') !== original) return page
  let index = 0
  const full_text = page.full_text.replace(/\s*\S/g, (chunk) => {
    const replacement = edits.get(index++)
    if (replacement == null) return chunk
    return replacement ? chunk.slice(0, -1) + replacement : ''
  })
  return { ...page, blocks, full_text }
}

// Operate on the in-memory view of both cached and freshly imported OCR.
// No network, migrations or writes to the original OCR are needed.
export function applyOcrCorrections(bookId, pages) {
  if (!pages) return pages
  const fixes = bookId === 'norwegian_wood' ? norwegianWood : null
  return pages.map((page, i) => correctPage(page, fixes?.[i + 1]))
}
