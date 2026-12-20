import { explanationContext } from './explanationContext.js'

// Stay in the pipeline's reading order. Touching even one annotation on a
// manga bubble excludes the whole bubble, including its other columns.
function units(page) {
  return (page?.blocks ?? []).flatMap(({ manga, paragraphs = [] }) =>
    manga ? [paragraphs] : paragraphs.map(paragraph => [paragraph]))
}

function text(paragraphs) {
  return paragraphs.map(p => p.text?.trim()).filter(Boolean).join('\n')
}

function selectedUnits(page, region) {
  if (!page?.width || !page.height) return null
  const left = region.x * page.width
  const top = region.y * page.height
  const right = (region.x + region.width) * page.width
  const bottom = (region.y + region.height) * page.height
  const overlaps = ({ bounding_box: box }) => box &&
    box.x < right && box.x + box.w > left && box.y < bottom && box.y + box.h > top
  const touched = group => group.some(p => p.words?.some(overlaps) || p.ruby?.some(overlaps))
  const groups = units(page)
  const first = groups.findIndex(touched)
  if (first === -1) return null
  // A crop can include several nonconsecutive bubbles. Neither the selected
  // dialogue nor anything between its endpoints belongs in adjacent context.
  return {
    before: groups.slice(0, first).map(text),
    after: groups.slice(groups.findLastIndex(touched) + 1).map(text),
  }
}

// selectedPageRegions returns the right page before the left. A crop may
// cross the gutter but touch text only on the second page.
export function imageStoryContext(pages, pageIndex, regions) {
  if (!Array.isArray(pages) || !regions?.length) return explanationContext([], [])
  let start = pageIndex + regions[0].offset
  let before
  let after = []
  let manga = false
  for (const region of regions) {
    const index = pageIndex + region.offset
    const selection = selectedUnits(pages[index], region)
    if (!selection) continue
    if (!before) {
      start = index
      before = selection.before
      manga = pages[index].blocks.every(block => block.manga)
    }
    // Only look ahead when the final cropped page has a known endpoint.
    if (region === regions.at(-1)) {
      after = selection.after.filter(Boolean).slice(0, 6)
      // Only reconstructed manga provides reliable bubble order across
      // pages. Don't skip blank art, missing OCR or a change of format.
      if (!manga || !pages[index].blocks.every(block => block.manga)) break
      for (let i = index + 1; after.length < 6 && i <= index + 2; i++) {
        if (!pages[i]?.blocks?.every(block => block.manga)) break
        const next = units(pages[i]).map(text).filter(Boolean)
        if (!next.length) break
        after.push(...next.slice(0, 6 - after.length))
      }
    }
  }

  const previous = []
  for (let i = start - 1; i >= 0 && start - i <= 12; i--) {
    const lines = units(pages[i]).map(text).filter(Boolean)
    if (!lines.length) break
    previous.unshift(...lines)
  }
  // Artwork or missing OCR cannot anchor the surrounding dialogue. Never
  // fall back to full_text, which could include the crop and later events.
  if (!before) return {
    storyContext: Array.from(previous.join('\n')).slice(-3000).join(''),
    precedingContext: '',
    followingContext: '',
  }
  return explanationContext(previous.concat(before), after, manga)
}
