import { useCallback, useEffect, useState } from 'react'
import { getDict, saveDict } from '../db'
import { lookupTap } from '../utils/readerLookup'
import { createDictionaryCache } from '../utils/offline'
import { watchDevice } from '../utils/device'
import { readerAsset } from '../utils/readerApi'

const dictionary = createDictionaryCache({
  read: getDict,
  write: saveDict,
  async download(version) {
    const download = await readerAsset({ kind: 'dictionary', version })
    const response = await download()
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
    const unwatch = watchDevice(paired => { if (paired) retry() })
    dictionary.get().then((value) => {
      if (!cancelled) setResult(value)
    }).catch((err) => {
      if (cancelled) return
      setError(err.name === 'PairingRequiredError' ? err.message
        : 'Dictionary unavailable. Connect to the internet and try again.')
      window.addEventListener('online', retry, { once: true })
    })
    return () => {
      cancelled = true
      unwatch()
      window.removeEventListener('online', retry)
    }
  }, [attempt, result, retry])

  const lookup = useCallback((tokenizer, lookupTarget) => (
    result ? lookupTap(result.data, tokenizer, lookupTarget) : []
  ), [result])

  return { ready: !!result, cached: !!result?.cached, error, retry, lookup }
}
