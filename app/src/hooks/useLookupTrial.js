import { useLayoutEffect, useMemo, useRef, useState } from 'react'
import { createLookupSession, lookupDetails } from '../utils/lookupEvent.js'
import { recordLookup, withdrawLookup } from '../utils/trial.js'

export function useLookupTrial(match, tap, manual, editing) {
  const [session] = useState(() => createLookupSession())
  const mounted = useRef(false)
  const details = useMemo(() => lookupDetails(match, tap, manual), [match, tap, manual])

  useLayoutEffect(() => {
    session.select(details, match?.offset, editing)
  }, [session, details, match?.offset, editing])

  useLayoutEffect(() => {
    mounted.current = true
    let saved = false
    let pending = Promise.resolve()
    function save(snapshot) {
      if (!snapshot) return
      pending = pending.then(async () => {
        if (snapshot.withdraw) {
          if (saved) await withdrawLookup(snapshot.withdraw)
          saved = false
        } else {
          saved = (await recordLookup(snapshot)) !== false
        }
      }).catch(() => {
        // A trial storage failure must never interfere with the dictionary.
      })
    }
    function hide() { save(session.hide()) }
    function visibility() {
      if (document.hidden) hide()
      else session.show()
    }
    visibility()
    document.addEventListener('visibilitychange', visibility)
    window.addEventListener('pagehide', hide)
    window.addEventListener('pageshow', visibility)
    return () => {
      mounted.current = false
      document.removeEventListener('visibilitychange', visibility)
      window.removeEventListener('pagehide', hide)
      window.removeEventListener('pageshow', visibility)
      const snapshot = session.hide()
      // StrictMode immediately mounts again in development.
      queueMicrotask(() => { if (!mounted.current) save(snapshot) })
    }
  }, [session])
  return { key: details?.key, mark: session.mark }
}
