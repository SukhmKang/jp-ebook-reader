import { useMemo } from 'react'
import { hitTest, pageTargets } from '../utils/ocrTap'

export default function WordOverlay({ ocrPage, imageRect, onWordTap }) {
  const targets = useMemo(() => pageTargets(ocrPage), [ocrPage])
  if (!targets.length || !imageRect?.width || !imageRect.height) return null

  function handleClick(event) {
    const bounds = event.currentTarget.getBoundingClientRect()
    const scaleX = imageRect.width / ocrPage.width
    const scaleY = imageRect.height / ocrPage.height
    const x = (event.clientX - bounds.left - imageRect.offsetX) / scaleX
    const y = (event.clientY - bounds.top - imageRect.offsetY) / scaleY
    const tap = hitTest(targets, x, y, scaleX, scaleY)
    if (!tap) return
    event.stopPropagation()
    const pageText = ocrPage.blocks
      .flatMap((block) => block.paragraphs?.map((p) => p.text) ?? [])
      .join('\n')
    onWordTap({ ...tap, pageText })
  }

  return <div className="absolute inset-0 cursor-pointer" onClick={handleClick} />
}
