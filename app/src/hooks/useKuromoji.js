import { useEffect, useState } from 'react'

// kuromoji is loaded as a global via public/kuromoji.js script tag
let tokenizerSingleton = null
let buildPromise = null

function getTokenizer() {
  if (tokenizerSingleton) return Promise.resolve(tokenizerSingleton)
  buildPromise ??= new Promise((resolve, reject) => {
    window.kuromoji.builder({ dicPath: '/kuromoji' }).build((err, tokenizer) => {
      if (err) return reject(err)
      tokenizerSingleton = tokenizer
      resolve(tokenizer)
    })
  }).finally(() => { buildPromise = null })
  return buildPromise
}

export function useKuromoji() {
  const [failed, setFailed] = useState(false)
  const [attempt, setAttempt] = useState(0)
  function retry() {
    setFailed(false)
    setAttempt(n => n + 1)
  }
  const [tokenizer, setTokenizer] = useState(() => tokenizerSingleton)

  useEffect(() => {
    if (tokenizer) return
    let cancelled = false
    getTokenizer().then((value) => {
      if (!cancelled) setTokenizer(value)
    }).catch((err) => {
      if (!cancelled) setFailed(true)
      console.warn('[kuromoji] continuing without tokenizer:', err)
    })
    return () => { cancelled = true }
  }, [tokenizer, attempt])

  return { tokenizer, ready: !!tokenizer, failed, retry }
}
