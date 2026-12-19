const kanji = /[\p{Unified_Ideograph}〇]/u
const excerpt = (text, length) => Array.from(text ?? '').slice(0, length).join('')

// Use the selected spelling that actually matched JMdict. An entry's first
// headword can introduce kanji for a kana lookup or change the printed kanji.
export function lookupDetails(match, tap, manual) {
  const group = match?.groups?.[0]
  const entry = group?.entries?.[0]
  if (!entry || !kanji.test(match.span) || !kanji.test(group.term)) return null
  const term = group.term.normalize('NFKC')
  const reading = (entry.readings?.[0] || entry.reading || '').normalize('NFKC')
    .replace(/[ァ-ヶ]/g, c => String.fromCharCode(c.charCodeAt(0) - 0x60))
  if (term.length > 64 || reading.length > 64 || match.span.length > 64) return null
  const star = entry.contextualSenseId &&
    entry.senses?.find(sense => sense.id === entry.contextualSenseId)
  return {
    key: `${term}|${reading}`,
    term, reading,
    // Never store an edit field, explanation prompt, or text surrounding the word.
    surface: manual ? term : match.span,
    sense: excerpt(star?.glosses?.join('; '), 100),
    book: excerpt(tap.bookId, 120),
    page: Number.isInteger(tap.pageNumber) ? tap.pageNumber : 0,
    manual: !!manual,
    name: !!match.name,
  }
}

function localDay(at) {
  const date = new Date(at)
  const pad = n => String(n).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`
}

// One id per popup, including any saves made before iPadOS suspends the
// reader. A correction replaces the draft and starts its own visible timer.
export function createLookupSession({
  clock = () => performance.now(),
  wall = () => Date.now(),
  uuid = () => globalThis.crypto?.randomUUID?.(),
} = {}) {
  let id, draft, offset
  let visible = false
  let editing = false
  let started = null

  function updateTimer() {
    if (visible && draft && !editing) {
      started ??= clock()
    } else if (started !== null) {
      draft.ms += clock() - started
      started = null
    }
  }

  return {
    select(details, start, isEditing) {
      if (!details || details.key !== draft?.key || details.surface !== draft.surface ||
          details.manual !== draft.manual || offset !== start) {
        started = null
        offset = start
        draft = null
        if (details) {
          id ??= uuid()
          const at = wall()
          draft = {
            id, at, day: localDay(at), ...details,
            ms: 0, scroll: false, expanded: false, explain: false,
          }
        }
      } else {
        // An arriving tokenizer can refine the same result after first paint.
        Object.assign(draft, details)
      }
      editing = isEditing
      updateTimer()
    },
    mark(signal) {
      if (started !== null) draft[signal] = true
    },
    show() {
      visible = true
      updateTimer()
    },
    hide() {
      if (!visible) return null
      visible = false
      updateTimer()
      // A resumed session can end on kana or an unmatched correction. Remove
      // the prior checkpoint instead of treating it as the final selection.
      if (!draft?.id) return id ? { withdraw: id } : null
      return { ...draft, ms: Math.min(86400000, Math.round(draft.ms)) }
    },
  }
}
