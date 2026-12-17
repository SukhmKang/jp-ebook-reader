import { useCallback, useEffect, useRef, useState } from 'react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { useExplanation } from '../hooks/useExplanation'
import { explainImageInJapanese } from '../utils/openai'
import PenButton from './PenButton'

export default function ImageExplainPopup({ imageData, storyContext, onClose }) {
  const [userPrompt, setUserPrompt] = useState('')
  const overlayRef = useRef(null)

  const send = useCallback((prompt, append, signal) => {
    if (!navigator.onLine) throw new Error('Image explanations require a connection.')
    return explainImageInJapanese(imageData, append, prompt, storyContext, signal)
  }, [imageData, storyContext])
  const { explain, explaining, explanation, error } = useExplanation(send, true)

  // Keep the sheet attached to the visible screen when iOS page zoom changes
  // the visual viewport. CSS position: fixed alone remains tied to the layout
  // viewport, which can leave the sheet partly offscreen while zoomed.
  useEffect(() => {
    const vv = window.visualViewport
    if (!vv) return

    function update() {
      if (!overlayRef.current) return
      overlayRef.current.style.top = `${vv.offsetTop}px`
      overlayRef.current.style.left = `${vv.offsetLeft}px`
      overlayRef.current.style.width = `${vv.width}px`
      overlayRef.current.style.height = `${vv.height}px`
    }

    update()
    vv.addEventListener('scroll', update)
    vv.addEventListener('resize', update)
    return () => {
      vv.removeEventListener('scroll', update)
      vv.removeEventListener('resize', update)
    }
  }, [])

  return (
    <div
      ref={overlayRef}
      className="fixed z-50"
      style={{ top: 0, left: 0, width: '100vw', height: '100vh' }}
      onClick={onClose}
    >
      <div
        className="absolute bottom-0 left-0 right-0 max-h-[70vh] overflow-y-auto rounded-t-2xl border-t-2 px-4 pb-4 shadow-2xl"
        style={{ background: 'var(--ink-soft)', borderColor: 'var(--vermillion)' }}
        onClick={(event) => event.stopPropagation()}
      >
        <div className="flex items-center justify-between py-3">
          <div className="flex items-center gap-3">
            <img src={imageData} alt="Selected manga region" className="h-16 max-w-28 rounded object-contain" />
            <div>
              <p className="font-display text-sm" style={{ color: 'var(--paper)' }}>画像から説明</p>
            </div>
          </div>
          <button className="text-xl" style={{ color: 'var(--paper-faint)' }} onClick={onClose}>×</button>
        </div>

        <div className="mb-3 flex gap-2">
          <input
            value={userPrompt}
            onChange={(event) => setUserPrompt(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'Enter' && !event.nativeEvent.isComposing && !explaining) explain(userPrompt)
            }}
            placeholder="追加の質問（任意）"
            className="min-w-0 flex-1 rounded-sm px-3 py-2 text-sm outline-none focus:ring-1"
            style={{ background: 'var(--ink)', color: 'var(--paper)' }}
          />
          <PenButton
            onPress={() => explain(userPrompt)}
            disabled={explaining}
            className="rounded-sm border px-3 text-xs disabled:opacity-50"
            style={{ borderColor: 'var(--vermillion)', color: 'var(--vermillion)' }}
          >
            再説明
          </PenButton>
        </div>

        {explaining && !explanation && <p className="text-sm" style={{ color: 'var(--paper-faint)' }}>画像を読んでいます…</p>}
        {error && <p className="text-sm" style={{ color: 'var(--vermillion)' }}>{error}</p>}
        {explanation && (
          <div className="prose prose-sm prose-invert max-w-none leading-relaxed" style={{ color: 'var(--paper-dim)' }}>
            <ReactMarkdown remarkPlugins={[remarkGfm]}>{explanation}</ReactMarkdown>
            {explaining && <span className="animate-pulse">▌</span>}
          </div>
        )}
      </div>
    </div>
  )
}
