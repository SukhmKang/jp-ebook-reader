import { buildStoryContext } from './storyContext.js'

function beforeSelection(page, region) {
  if (!page?.width || !page.height) return null
  const left = region.x * page.width
  const top = region.y * page.height
  const right = (region.x + region.width) * page.width
  const bottom = (region.y + region.height) * page.height
  const overlaps = ({ bounding_box: box }) => box &&
    box.x < right && box.x + box.w > left && box.y < bottom && box.y + box.h > top

  // The manga pipeline has already ordered the bubbles. A partial selection
  // of a bubble (including only its furigana) excludes the entire bubble.
  const paragraphs = []
  for (const block of page.blocks ?? []) {
    const first = paragraphs.length
    for (const paragraph of block.paragraphs ?? []) {
      if (paragraph.words?.some(overlaps) || paragraph.ruby?.some(overlaps)) {
        return block.manga ? paragraphs.slice(0, first) : paragraphs
      }
      paragraphs.push(paragraph)
    }
  }
  return null
}

// selectedPageRegions returns the right page before the left. A crop may
// cross the gutter but touch text only on the second page.
export function imageStoryContext(pages, pageIndex, regions) {
  if (!Array.isArray(pages) || !regions?.length) return ''
  // If only artwork or unrecognized text was selected, stop before the
  // earliest selected page. Its position within the story is unknown.
  let index = pageIndex + regions[0].offset
  let paragraphs = []
  for (const region of regions) {
    const prefix = beforeSelection(pages[pageIndex + region.offset], region)
    if (prefix) {
      index = pageIndex + region.offset
      paragraphs = prefix
      break
    }
  }
  // Never pass the selected page's full_text as a fallback for an empty
  // prefix. It contains the selection and the remainder of the page.
  const preceding = pages.slice(0, index)
  preceding.push({ blocks: [{ paragraphs }] })
  return buildStoryContext(preceding, index)
}
