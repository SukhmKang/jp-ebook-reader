// A vertical wrap moves one column left, from the bottom margin to the top.
// Measure distances in character widths so this works at different scan DPIs.
function wrap(right, left, height) {
  const a = right?.bounding_box
  const b = left?.bounding_box
  if (!a || !b) return null
  const width = (a.w + b.w) / 2
  const step = (a.x + a.w / 2) - (b.x + b.w / 2)
  const bottom = a.y + a.h
  if (!(width > 0 && width < height / 16 && Math.abs(a.w - b.w) < width * 0.3)) return null
  if (!(bottom >= height * 0.85 && bottom <= height && b.y >= 0 && b.y <= height * 0.15)) return null
  if (!(step >= width * 1.1 && step <= width * 2.6)) return null
  return { width, step, bottom, top: b.y }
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
      if (previous?.text && para.text &&
          /[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}々ー]$/u.test(previous.text) &&
          /^[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}々ー]/u.test(para.text)) {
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
  const width = median('width')
  const step = median('step')
  const top = median('top')
  const bottom = median('bottom')
  const aligned = edge =>
    Math.abs(edge.width - width) < width * 0.2 &&
    Math.abs(edge.step - step) < width * 0.3 &&
    Math.abs(edge.bottom - bottom) < width * 0.45 &&
    Math.abs(edge.top - top) < width * 0.45

  if (samples.filter(aligned).length < 3) return links
  for (const { previous, para, edge } of candidates) {
    if (aligned(edge)) links.set(previous, para)
  }
  return links
}
