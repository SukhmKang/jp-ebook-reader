const hiragana = /^[ぁ-ゖ]$/u
const maxSpan = 32

// Sung or drawn-out hiragana can put a length mark between several morae.
// Only normalize for dictionary retrieval. The UI still addresses the
// original string, including the final held note and any tapped ー.
export function stretchedKana(text, hit, recordsForTerm) {
  if (!Number.isSafeInteger(hit) || !/^[ぁ-ゖー]$/u.test(text?.[hit])) return null
  const from = Math.max(0, hit - maxSpan + 1)
  const window = text.slice(from, hit + maxSpan)
  if (!/ー[ぁ-ゖ]+ー[ぁ-ゖ]/u.test(window)) return null

  let best = null
  for (let offset = from; offset <= hit; offset++) {
    if (!hiragana.test(text[offset])) continue
    let term = ''
    let marks = 0
    for (let i = offset; i < offset + maxSpan && i < text.length; i++) {
      if (text[i] === 'ー' && hiragana.test(text[i - 1])) {
        marks++
        continue
      }
      if (!hiragana.test(text[i])) break
      term += text[i]
      const end = i + (text[i + 1] === 'ー' ? 2 : 1)
      if (marks < 2 || term.length < 4 || hit >= end || end - offset > maxSpan) continue
      if (best && term.length <= best.groups[0].term.length) continue

      const entries = recordsForTerm(term)
      if (entries.length !== 1 || !entries[0].common) continue
      const entry = entries[0]
      if (!(entry.readings ?? [entry.reading]).includes(term)) continue
      const span = text.slice(offset, end)
      if (recordsForTerm(span).length) continue
      best = { span, offset, groups: [{ span, term, entries }], ranking: null, uncertain: false, name: null }
    }
  }
  return best
}
