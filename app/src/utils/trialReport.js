// One implementation for the offline trial and the later replay on the Mac.
// Keep rejected observations too, so changing a rule doesn't need another week.
const glyphs = text => [...text.normalize('NFKC')].filter(c => /[\p{Unified_Ideograph}〇]/u.test(c))

function intent(event) {
  if (event.ms < 1000) return 'quick'
  if (event.explain) return 'explanation'
  if (event.expanded) return 'more meanings'
  if (event.scroll) return 'scrolled'
  return event.ms >= 3000 ? 'dwell' : 'brief'
}

export function trialReport({ profile, ranks, rows }) {
  const kanji = new Set(profile.kanji)
  const known = new Set(profile.known.map(w => w.normalize('NFKC')))
  const excluded = new Set()
  const events = []
  for (const { id, value } of rows) {
    if (id.startsWith('exclude:')) {
      if (value) excluded.add(id.slice(8))
    } else if (value && glyphs(value.surface).length && glyphs(value.term).length) {
      events.push(value)
    }
  }
  events.sort((a, b) => a.at - b.at)
  const groups = new Map()
  for (const event of events) {
    if (!groups.has(event.key)) groups.set(event.key, [])
    groups.get(event.key).push(event)
  }
  const words = []
  for (const [key, lookups] of groups) {
    const { term, reading } = lookups[0]
    const rank = ranks[term] ?? null
    const needed = rank && rank <= 2000 ? 3 : rank && rank <= 5000 ? 2 : 1
    const days = new Set()
    let qualifiedAt = null
    const attempts = lookups.map(event => {
      const signal = intent(event)
      const missing = [...new Set(glyphs(event.surface + term))].filter(c => !kanji.has(c))
      let reason
      if (excluded.has(key)) reason = 'Marked known'
      else if (known.has(term) || known.has(event.surface)) reason = 'Known in Anki'
      else if (missing.length) reason = 'Awaiting ' + missing.join(' ')
      else if (event.name) reason = 'Likely name'
      else if (signal === 'quick') reason = 'Under one second'
      else if (signal === 'brief') reason = 'Brief glance'
      else {
        days.add(event.day)
        if (!qualifiedAt && days.size >= needed) qualifiedAt = event.at
        reason = qualifiedAt ? 'Would add' : 'Waiting for another day'
      }
      return { ...event, signal, reason }
    })
    const last = attempts.at(-1)
    const reason = qualifiedAt ? 'Would add' : days.size ? 'Waiting for another day' : last.reason
    words.push({
      key, term, reading, rank, needed, days: days.size, reason, qualifiedAt,
      lastAt: last.at, attempts,
    })
  }
  words.sort((a, b) => b.lastAt - a.lastAt)
  return {
    asOf: profile.asOf,
    readingDays: new Set(events.map(e => e.day)).size,
    lookups: events.length,
    candidates: words.filter(word => word.qualifiedAt).length,
    words,
  }
}
