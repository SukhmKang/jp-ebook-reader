import { useCallback, useEffect, useRef, useState } from 'react'

export function useExplanation(send, automatic = false) {
  const active = useRef(null)
  const [result, setResult] = useState(null)

  const explain = useCallback(async (prompt = '') => {
    active.current?.abort()
    const controller = new AbortController()
    active.current = controller
    const { signal } = controller
    setResult({ send, explaining: true, explanation: '', error: null })
    try {
      await send(prompt, chunk => {
        if (!signal.aborted) setResult(s => ({ ...s, explanation: s.explanation + chunk }))
      }, signal)
    } catch (error) {
      if (!signal.aborted) setResult(s => ({ ...s, error: error.message }))
    } finally {
      if (!signal.aborted) {
        active.current = null
        setResult(s => ({ ...s, explaining: false }))
      }
    }
  }, [send])

  useEffect(() => {
    const timer = automatic ? setTimeout(() => explain(), 0) : null
    return () => {
      clearTimeout(timer)
      active.current?.abort()
    }
  }, [automatic, explain])

  // A new region or passage should never show the previous one's answer.
  if (result?.send !== send) return { explain, explaining: automatic, explanation: '', error: null }
  return { explain, explaining: result.explaining, explanation: result.explanation, error: result.error }
}
