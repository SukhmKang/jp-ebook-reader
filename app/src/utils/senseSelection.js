import { eligibleSenseIds, orderByGrammar, rubyEvidence } from './senseGrammar.js'

export const LOOKUP_VERSION = 3
export const SENSE_MODEL = 'typesafe/jev-1.16'

// A compact, synchronous change detector for the offline popup. Include
// position so two occurrences in a paragraph cannot share a decision.
// Billing/checkpoint reuse uses a separate SHA-256 of the actual API input.
export function senseKey(dictionary, text, offset, target, ids, reading) {
  // Keep the v3 hash byte-for-byte identical for books without ruby.
  const parts = [dictionary, text, offset, target, [...ids].sort()]
  if (reading) parts.push(reading)
  const input = JSON.stringify(parts)
  let a = 2166136261
  let b = 5381
  for (let i = 0; i < input.length; i++) {
    const code = input.charCodeAt(i)
    a = Math.imul(a ^ code, 16777619)
    b = Math.imul(b, 33) ^ code
  }
  return [a, b].map(n => (n >>> 0).toString(16).padStart(8, '0')).join('')
}

// A shared window for a run of nearby questions. Reserve space on both
// sides and never cut a 32-character dictionary span. Offsets inside a
// word remain UTF-16, but Python and Jev count Unicode code points.
export function passageAt(text, offset, words) {
  const start = Array.from(text.slice(0, offset)).length
  const from = Math.floor(start / 96) * 96 - 128
  const before = from < 0 ? Array.from(words?.[0]?.before ?? '').slice(from) : []
  const content = Array.from(text)
  const end = from + 256
  const after = Array.from(words?.at(-1)?.after ?? '').slice(0, Math.max(0, end - content.length))
  const context = [...before, ...content.slice(Math.max(0, from), end), ...after].join('')
  return { context, charOffset: before.length + start - Math.max(0, from) }
}

export function decisionAt(tap, offset) {
  if (tap.manual) return null
  const origin = tap.words?.findLast(item => item.charOffset <= offset)
  if (!origin) return offset === tap.charOffset ? tap.senseRanking : null
  const index = offset - origin.charOffset
  if (index >= origin.word.text.length) return null
  return index === 0 ? origin.word.sense_ranking : origin.word.sense_rankings?.[index]
}

function promote(items, at) {
  if (at <= 0) return items
  return [items[at], ...items.slice(0, at), ...items.slice(at + 1)]
}

// Only the selected sense moves. Leave every alternative accessible in
// grammar-aware order, including entries outside the model's shortlist.
function highlight(groups, id) {
  const ordered = groups.map(group => {
    const index = group.entries.findIndex(e => e.senses?.some(s => s.id === id))
    if (index < 0) return group
    const [entry, ...rest] = promote(group.entries, index)
    const senses = promote(entry.senses, entry.senses.findIndex(s => s.id === id))
    const meanings = senses.map(s => s.glosses.join('; '))
    return { ...group, entries: [{ ...entry, senses, meanings, contextualSenseId: id }, ...rest] }
  })
  return promote(ordered, ordered.findIndex(g => g.entries[0]?.contextualSenseId === id))
}

export function selectSense(groups, token, saved, dictionary, text, offset, words, ruby) {
  const printed = rubyEvidence(groups, ruby, offset)
  const ordered = orderByGrammar(groups, token, printed)
  const fallback = { groups: ordered, ranking: null, uncertain: false }
  const target = groups[0].span
  // Never let a prediction from an old model or a different query override
  // a contextual reading. Legacy books continue to work offline.
  if (!dictionary || saved?.lookupVersion !== LOOKUP_VERSION || saved.target !== target) return fallback
  const ids = eligibleSenseIds(groups, token, printed)
  const passage = passageAt(text, offset, words)
  if (ids.size < 2 || saved.key !== senseKey(dictionary, passage.context, passage.charOffset, target, ids, printed?.reading)) return fallback
  const { id, score, second } = saved
  if ((id !== null && !ids.has(id)) || !Number.isFinite(score) || !Number.isFinite(second) ||
      second < 0 || score < second || score > 1 || score + second > 1.00001) return fallback

  // Display policy only. A low-margin guess or explicit abstention should
  // never displace the dictionary's default or imply certainty.
  if (id === null || score < 0.60 || score - second < 0.25) {
    return { ...fallback, ranking: saved, uncertain: true }
  }
  return { groups: highlight(ordered, id), ranking: saved, uncertain: false }
}
