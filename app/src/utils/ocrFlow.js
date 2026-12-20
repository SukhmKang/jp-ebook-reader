const japanese = /[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}]/u
export const center = box => box.x + box.w / 2

function continuousText(a, b) {
  return /[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}々ー]$/u.test(a) &&
    /^[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}々ー]/u.test(b)
}

// A vertical wrap moves one column left, from the bottom margin to the top.
// Measure distances in character widths so this works at different scan DPIs.
function wrap(right, left, height, gridWidth) {
  const a = right?.bounding_box
  const b = left?.bounding_box
  if (!a || !b) return null
  const width = gridWidth ?? (a.w + b.w) / 2
  const step = center(a) - center(b)
  const bottom = a.y + a.h
  if (!(width > 0 && width < height / 16)) return null
  if (gridWidth) {
    // One OCR box may include extra whitespace or ruby. The other must
    // still be body text, and both centers must follow the column pitch.
    const small = Math.min(a.w, b.w)
    const large = Math.max(a.w, b.w)
    if (small < width * 0.7 || small > width * 1.2 || large < width * 0.8 || large > width * 1.6) return null
  } else if (!(Math.abs(a.w - b.w) < width * 0.3)) return null
  if (!(bottom >= height * 0.85 && bottom <= height && b.y >= 0 && b.y <= height * 0.15)) return null
  if (!(step >= width * 1.1 && step <= width * 2.6)) return null
  return { width, step, bottom, top: b.y }
}

function aligned(edge, { width, step, top, bottom }) {
  return Math.abs(edge.width - width) < width * 0.2 &&
    Math.abs(edge.step - step) < width * 0.3 &&
    Math.abs(edge.bottom - bottom) < width * 0.45 &&
    Math.abs(edge.top - top) < width * 0.45
}

// Infer the page's normal spacing from wraps *within* OCR paragraphs.
// Sparse panels or isolated captions cannot establish a prose layout.
export function linkColumns(page) {
  const links = new Map()
  const samples = []
  const candidates = []
  for (const block of page?.blocks ?? []) {
    // Manga bubbles have already been reconstructed in print order.
    // Their sparse columns cannot establish (or follow) prose margins.
    if (block.manga === true) continue
    let previous
    for (const para of block.paragraphs ?? []) {
      const words = para.words ?? []
      for (let i = 1; i < words.length; i++) {
        const sample = wrap(words[i - 1], words[i], page.height)
        if (sample) samples.push(sample)
      }
      if (previous?.text && para.text && continuousText(previous.text, para.text)) {
        const edge = wrap(previous.words?.at(-1), words[0], page.height)
        if (edge) candidates.push({ previous, para, edge })
      }
      previous = para
    }
  }
  if (!candidates.length || samples.length < 3) return links

  function median(key) {
    return samples.map(sample => sample[key]).sort((a, b) => a - b)[Math.floor(samples.length / 2)]
  }
  const grid = { width: median('width'), step: median('step'), top: median('top'), bottom: median('bottom') }
  if (samples.filter(edge => aligned(edge, grid)).length < 3) return links
  for (const { previous, para, edge } of candidates) {
    if (aligned(edge, grid)) links.set(previous, para)
  }
  return links
}

export function verticalWidth(rows, height) {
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

// A page of short paragraphs may have no wraps *inside* a paragraph.
// Infer the same margins and pitch from the printed columns themselves.
// Keep this extra evidence out of linkColumns: its segmentation is part of
// the saved sense keys in books already on the device.
function proseGrid(rows, height) {
  const width = verticalWidth(rows, height)
  if (!width) return null
  const boxes = rows.flatMap(row => row.words.map(w => w.word.bounding_box))
    .filter(b => b && Math.abs(b.w - width) < width * 0.25 && b.y > height * 0.02 && b.y + b.h < height * 0.98)
    .sort((a, b) => center(b) - center(a))
  const columns = []
  for (const box of boxes) {
    let column = columns.at(-1)
    if (!column || column.x - center(box) > width * 0.6) {
      column = { x: center(box), top: height, bottom: 0, count: 0, ink: 0 }
      columns.push(column)
    }
    column.top = Math.min(column.top, box.y)
    column.bottom = Math.max(column.bottom, box.y + box.h)
    column.count++
    column.ink += box.h
  }
  const body = columns.filter(c => c.count >= 4 && c.bottom - c.top > height * 0.25)
  // Older manga may lack a manga flag. Separate speech bubbles at the top
  // and bottom of a page leave most of the column empty.
  const dense = body.filter(c => c.ink >= height * 0.6).length
  if (!dense) return null
  const steps = body.slice(1).map((c, i) => body[i].x - c.x)
    .filter(step => step >= width * 1.1 && step <= width * 2.6).sort((a, b) => a - b)
  const step = steps[Math.floor(steps.length / 2)]
  if (!step || (dense < 3 && steps.filter(s => Math.abs(s - step) < width * 0.3).length < 2)) return null
  const tops = body.map(c => c.top)
  return { width, step, tops, top: Math.min(...tops), bottom: Math.max(...body.map(c => c.bottom)) }
}

export function lookupBreaks(page, rows) {
  const breaks = new Set()
  if (page?.blocks?.some(b => b.manga)) return breaks
  let grid
  for (let i = 1; i < rows.length; i++) {
    const previous = rows[i - 1]
    const next = rows[i]
    const end = previous.words.at(-1)
    const start = next.words[0]
    if (!end || !start || !continuousText(previous.text, next.text)) continue
    const adjacent = end.blockIndex === start.blockIndex
      ? end.paragraphIndex + 1 === start.paragraphIndex
      : end.blockIndex + 1 === start.blockIndex && start.paragraphIndex === 0 &&
        end.paragraphIndex + 1 === page.blocks[end.blockIndex].paragraphs.length
    const box = end.word.bounding_box
    if (!adjacent || !box || box.y + box.h < page.height * 0.85) continue
    grid ??= proseGrid(rows, page.height)
    if (!grid) break
    const edge = wrap(end.word, start.word, page.height, grid.width)
    if (!edge) continue
    // A short continuation may start above the first substantial column.
    // Inset lists can also have their own repeated margin. Require stronger
    // evidence there to avoid bridging dropped kana or a paragraph indent.
    const inset = /\p{Script=Han}$/u.test(previous.text) && /^\p{Script=Han}/u.test(next.text) &&
      grid.tops.filter(y => Math.abs(y - edge.top) < grid.width * 0.35).length >= 3
    const top = inset || (edge.top < grid.top && edge.top >= grid.top - grid.width * 1.5)
      ? edge.top : grid.top
    if (aligned(edge, { ...grid, top })) breaks.add(i)
  }
  return breaks
}
