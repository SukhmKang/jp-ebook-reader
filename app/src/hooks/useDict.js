import { useCallback, useEffect, useState } from 'react'
import { getDict, saveDict } from '../db'
import { lookupTap } from '../utils/readerLookup'
import { createDictionaryCache } from '../utils/offline'

const dictionary = createDictionaryCache({
  read: getDict,
  write: saveDict,
  async download(version) {
    const base = import.meta.env.VITE_R2_PUBLIC_URL?.replace(/\/$/, '')
    if (!base) throw new Error('VITE_R2_PUBLIC_URL is not set')
    const response = await fetch(`${base}/jmdict-v${version}.json`)
    if (!response.ok) throw new Error(`Dictionary download failed (${response.status})`)
    return response.json()
  },
})

export function useDict() {
  const [result, setResult] = useState(() => dictionary.current)
  const [error, setError] = useState(null)
  const [attempt, setAttempt] = useState(0)
  const retry = useCallback(() => {
    setError(null)
    setAttempt((n) => n + 1)
  }, [])

  useEffect(() => {
    if (result) return
    let cancelled = false
    dictionary.get().then((value) => {
      if (!cancelled) setResult(value)
    }).catch((err) => {
      if (cancelled) return
      console.warn('[dictionary] load failed', err)
      setError('Dictionary unavailable. Connect to the internet and try again.')
      window.addEventListener('online', retry, { once: true })
    })
    return () => {
      cancelled = true
      window.removeEventListener('online', retry)
    }
  }, [attempt, result, retry])

  const lookup = useCallback((tokenizer, lookupTarget) => (
    result ? lookupTap(result.data, tokenizer, lookupTarget) : []
  ), [result])

  return { ready: !!result, cached: !!result?.cached, error, retry, lookup }
}
