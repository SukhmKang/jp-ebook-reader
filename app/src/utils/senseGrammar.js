import { deinflect, dictionaryTermsForCandidate, entryMatchesConditions } from './deinflect.js'
import { printedReading } from './furigana.js'

// The request builder and the reader must agree on what the model may promote.
// Always keep the full JMdict result in the popup, including other readings.
const hasKanji = /\p{Script=Han}/u
const hira = text => text.replace(/[ァ-ヶ]/g, c => String.fromCharCode(c.charCodeAt(0) - 0x60))

function permits(forms, text) {
  return !forms?.length || forms.includes('*') || forms.includes(text)
}

// Use the same deinflections on the pronunciation and the printed spelling,
// e.g. 通（かよ）った supports 通う but not 通る. Compare whole dictionary
// readings only. A special author reading can legitimately match none.
export function rubyEvidence(groups, ruby, offset) {
  const reading = printedReading(ruby, offset, groups[0].span)
  if (!reading) return null
  const surface = hira(reading.normalize('NFKC'))
  const forms = groups.some(g => g.term !== g.span)
    ? deinflect(surface).flatMap(dictionaryTermsForCandidate) : []
  const matches = new Map()
  for (const group of groups) {
    for (const entry of group.entries) {
      const readings = entry.readings ?? (entry.reading ? [entry.reading] : [])
      const supported = readings.filter(value => {
        const normalized = hira(value.normalize('NFKC'))
        if (group.term === group.span) return normalized === surface
        return forms.some(([term, conditions]) =>
          term === normalized && entryMatchesConditions(entry.pos, conditions))
      })
      if (supported.length) matches.set(entry, supported)
    }
  }
  return { reading, matches }
}

function grammar(token, group, entry, pos) {
  const exact = token.surface_form === group.span
  const lemma = token.basic_form === group.term
  const detail = token.pos_detail_1
  const type = token.conjugated_type ?? ''

  // A longer match can be a whole expression starting with this token. Only
  // apply its grammatical constraints to the token or its own inflection.
  // A written inflection can come from more than one lexical verb, e.g.
  // 通った (通る or 通う). Preserve both when the tokenizer guessed a lemma.
  if (!exact && !lemma && hasKanji.test(group.span) && token.pos === '動詞' &&
      detail === '自立' && group.term !== group.span && pos.some(p => /^v[15ksz]/.test(p))) return 2
  if (!exact && !lemma) return 0

  if (token.pos === '助動詞') {
    if (!pos.some(p => p === 'cop' || p.startsWith('aux'))) return 0
    // The same だ is past tense in 読んだ and copular in 学生だ.
    if (type === '特殊・タ') return entry.headword === 'た' ? 2 : 1
    if (type === '特殊・ダ') return pos.includes('cop') ? 2 : 1
    return entry.headword === token.basic_form ? 2 : 1
  }
  if (exact && (token.pos === '助詞' || (detail === '非自立' && group.span === 'の'))) {
    if (!pos.includes('prt')) return 0
    // で in the case particle 駅で vs the connective form of て in 読んで.
    if (detail === '格助詞' && group.span === 'で') return entry.headword === 'で' ? 2 : 1
    if (detail === '接続助詞' && group.span === 'で') return entry.headword === 'て' ? 2 : 1
    return 1
  }
  if (exact && token.pos === '連体詞') return pos.includes('adj-pn') ? 1 : 0
  if (exact && token.pos === '接続詞') return pos.includes('conj') ? 1 : 0
  if (exact && detail === '接尾') {
    if (token.pos_detail_2 === '助数詞' && pos.includes('ctr')) return 2
    return pos.some(p => ['suf', 'n-suf', 'ctr'].includes(p)) ? 1 : 0
  }
  if (lemma && token.pos === '動詞') {
    if (detail === '非自立' && pos.includes('aux-v')) return 3
    if (detail === '自立' && pos.includes('aux-v')) return 0
    if (type.startsWith('サ変') && pos.some(p => p.startsWith('vs'))) return 2
    if (type.startsWith('カ変') && pos.includes('vk')) return 2
    if (type.startsWith('一段') && pos.some(p => p.startsWith('v1'))) return 2
    if (type.startsWith('五段') && pos.some(p => p.startsWith('v5'))) return 2
    return pos.some(p => /^v[15ksz]/.test(p)) ? 1 : 0
  }
  if (lemma && token.pos === '形容詞') return pos.some(p => p.startsWith('adj-i')) ? 1 : 0
  return 0
}

function priority(token, group, entry, sense, printed) {
  if (!token && !printed) return 0
  const { term, span } = group
  const forms = hasKanji.test(term) ? sense.appliesToKanji : sense.appliesToKana
  if (!permits(forms, term)) return -1
  const pos = sense.pos?.length ? sense.pos : entry.pos ?? []
  let rank = token ? grammar(token, group, entry, pos) : 0
  if (printed?.matches.size) {
    const readings = printed.matches.get(entry)
    return readings?.some(r => permits(sense.appliesToKana, r)) ? rank + 4 : rank
  }

  // A dictionary reading covers the complete word. It can't be compared
  // with a fragment, the first token of a phrase or an inflected stem.
  if (token?.reading && token.reading !== '*' && token.surface_form === span &&
      term === span && hasKanji.test(span)) {
    const reading = hira(token.reading)
    const readings = entry.readings ?? (entry.reading ? [entry.reading] : [])
    if (readings.some(r => hira(r) === reading && permits(sense.appliesToKana, r))) rank += 4
  }
  return rank
}

export function eligibleSenseIds(groups, token, printed) {
  const ids = new Set()
  // 直 in the name 直子 can have dictionary entries without any of their
  // lexical meanings being plausible in the actual sentence.
  if (token?.pos_detail_1 === '固有名詞' && token.pos_detail_2 === '人名' &&
      groups[0]?.span.length <= token.surface_form.length) return ids

  // Unsupported printed readings still get a normal dictionary popup,
  // without asking Jev to endorse an incompatible pronunciation.
  if (printed && !printed.matches.size) return ids
  let best = printed ? 4 : 0
  for (const group of groups) {
    for (const entry of group.entries) {
      for (const sense of entry.senses ?? []) {
        const rank = priority(token, group, entry, sense, printed)
        if (rank < best) continue
        if (rank > best) {
          ids.clear()
          best = rank
        }
        ids.add(sense.id)
      }
    }
  }
  return ids
}

export function orderByGrammar(groups, token, printed) {
  if (!token && !printed) return groups
  // Stable sort at each level preserves dictionary order whenever syntax
  // can't distinguish the alternatives.
  const compare = (a, b) => b.rank - a.rank
  return groups.map(group => {
    const entries = group.entries.map(entry => {
      const supported = printed?.matches.get(entry)
      const preferred = supported && entry.readings?.length > 1
        ? { ...entry, readings: [...supported, ...entry.readings.filter(r => !supported.includes(r))] }
        : entry
      if (!entry.senses?.length) return { entry: preferred, rank: supported ? 4 : 0 }
      const ordered = entry.senses.map(sense => ({
        sense, rank: priority(token, group, entry, sense, printed),
      })).sort(compare)
      const senses = ordered.map(item => item.sense)
      return {
        rank: ordered[0].rank,
        entry: { ...preferred, senses, meanings: senses.map(s => s.glosses.join('; ')) },
      }
    }).sort(compare)
    return {
      rank: entries[0]?.rank ?? 0,
      group: { ...group, entries: entries.map(item => item.entry) },
    }
  }).sort(compare).map(item => item.group)
}
