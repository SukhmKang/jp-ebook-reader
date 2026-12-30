// This device's observations, not predictions. The Mac checks the current
// Anki collection and combines observations from all paired installations.
export function lookupLog(rows) {
  const days = new Set()
  const words = new Map()
  let lookups = 0
  for (const { id, value } of rows) {
    if (!value) continue // withdrawn lookup or undone exclusion
    const excluded = id.startsWith('exclude:')
    const key = excluded ? id.slice(8) : value.key
    if (!words.has(key)) {
      // A veto can sync before a popup closes or survive a corrected match.
      const [term, reading] = key.split('|')
      words.set(key, { key, term, reading, excluded: false, attempts: [] })
    }
    const word = words.get(key)
    if (excluded) word.excluded = true
    else {
      word.attempts.push(value)
      days.add(value.day)
      lookups++
    }
  }
  const sorted = Array.from(words.values())
  for (const word of sorted) word.attempts.sort((a, b) => a.at - b.at)
  const latest = word => word.attempts.at(-1)?.at ?? 0
  sorted.sort((a, b) => latest(b) - latest(a))
  return { lookups, readingDays: days.size, words: sorted }
}
