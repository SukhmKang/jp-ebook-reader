// Shared by the offline reader and the book preparation tool.
import { deinflect, entryMatchesConditions, dictionaryTermsForCandidate } from './deinflect.js'
import { decisionAt, selectSense } from './senseSelection.js'
import { printedReading } from './furigana.js'

const japanese = /[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}々]/u
const kana = /^[\p{Script=Hiragana}\p{Script=Katakana}ー]+$/u
const maxPrefix = 32

function japanesePrefixes(text) {
  const chars = []
  for (const char of text) {
    if (chars.length === maxPrefix || /[\s。、！？!?「」『』（）()［］[\]【】,;:…]/u.test(char)) break
    chars.push(char)
  }
  const prefixes = []
  while (chars.length) {
    const prefix = chars.join('')
    if (japanese.test(prefix)) prefixes.push(prefix)
    chars.pop()
  }
  return prefixes
}

// Preserve the printed span and offsets, even when e.g. ｶﾞ becomes ガ.
function spellings(span) {
  const variants = new Set([span])
  const normalized = span.normalize('NFKC')
  variants.add(normalized)
  if (/[a-z0-9]/i.test(normalized)) {
    variants.add(normalized.replace(/[a-z0-9]/gi, c => String.fromCharCode(c.charCodeAt(0) + 0xfee0)))
  }
  if (/[ァ-ヶ]/.test(normalized)) {
    variants.add(normalized.replace(/[ァ-ヶ]/g, c => String.fromCharCode(c.charCodeAt(0) - 0x60)))
  }
  // Alternate okurigana and loanword spellings in older print editions.
  // Try them only after dictionary spellings, without changing the OCR.
  if (normalized.startsWith('穏か')) variants.add(normalized.replace(/^穏か/, '穏やか'))
  if (/^膨[まみむめもん]/.test(normalized)) variants.add(normalized.replace(/^膨/, '膨ら'))
  if (/^[閉停]っ/.test(normalized)) variants.add(normalized.replace(/^([閉停])っ/, '$1まっ'))
  if (normalized.startsWith('謝ま')) variants.add(normalized.replace(/^謝ま/, '謝'))
  if (normalized === 'ピツァ') variants.add('ピッツァ')
  return variants
}

const POS_AFFINITY = {
  名詞: ['n', 'n-adv', 'n-pr', 'n-pref', 'n-suf', 'pn', 'vs', 'num'],
  動詞: ['v1', 'v5', 'vk', 'vs', 'vz'],
  形容詞: ['adj-i', 'adj-ix'],
  副詞: ['adv', 'adv-to'],
  連体詞: ['adj-pn'],
  助詞: ['prt'],
  助動詞: ['aux', 'aux-v', 'aux-adj', 'cop'],
  接続詞: ['conj'],
  接尾: ['suf', 'n-suf', 'ctr'],
}

function posAffinity(pos, classes = []) {
  const preferred = POS_AFFINITY[pos]
  return preferred && classes.some(c => preferred.includes(c.replace(/^(v5|v1|vs).*/, '$1'))) ? 1 : 0
}

function recordsForTerm(dict, term) {
  if (dict.terms && dict.entries) {
    const ids = dict.terms[term]
    return Array.isArray(ids) ? ids.map(id => dict.entries[id]).filter(Boolean) : []
  }
  return Array.isArray(dict[term]) ? dict[term] : []
}

function rankTuple(term, record, pos, lemma) {
  const head = record.headword ?? term
  const isKana = kana.test(term)
  return [
    term === lemma || head === lemma ? 1 : 0,
    posAffinity(pos, record.pos),
    !isKana && head === term ? 1 : 0,
    record.common ? 1 : 0,
    isKana && record.senses?.some(sense => sense.misc?.includes('uk')) ? 1 : 0,
    head === term ? 1 : 0,
    isKana && record.pos?.some(p => p.startsWith('vs')) ? 1 : 0,
    record.rare ? 0 : 1,
    -Array.from(head).length,
  ]
}

function compareRank(a, b) {
  for (let i = 0; i < a.length; i++) {
    if (a[i] !== b[i]) return b[i] - a[i]
  }
  return 0
}

function matchSpan(dict, span, pos, lemma, tokenText) {
  const groups = new Map()
  const seen = new Set()
  function add(term, conditions, lemmaOnly = false) {
    for (const record of recordsForTerm(dict, term)) {
      // Verb-negating ない is an auxiliary adjective in JMdict, but its
      // inflections (e.g. なかった) use the adjective conjugation rules.
      const negative = pos === '助動詞' && term === 'ない' && lemma === term &&
        record.pos?.includes('aux-adj') && entryMatchesConditions(['adj-i'], conditions)
      if (seen.has(record) || (!negative && !entryMatchesConditions(record.pos, conditions))) continue
      if (lemmaOnly && !posAffinity(pos, record.pos)) continue
      seen.add(record)
      if (!groups.has(term)) groups.set(term, [])
      groups.get(term).push({ record, rank: rankTuple(term, record, pos, lemma) })
    }
  }
  for (const spelling of spellings(span)) {
    for (const candidate of deinflect(spelling)) {
      for (const [term, conditions] of dictionaryTermsForCandidate(candidate)) add(term, conditions)
    }
    // Avoid adding unrelated readings to an exact match, e.g. カキ vs かき.
    if (groups.size) break
  }
  if (lemma && span === tokenText && lemma !== span) add(lemma, 0, true)

  const result = []
  for (const [term, matches] of groups) {
    matches.sort((a, b) => compareRank(a.rank, b.rank))
    result.push({ term, entries: matches.map(m => m.record), rank: matches[0].rank })
  }
  result.sort((a, b) => compareRank(a.rank, b.rank))
  const all = result.map(({ term, entries }) => ({ term, entries, span }))

  // Isolated kana have dozens of unrelated readings. For grammatical tokens
  // constrain the exact match, while keeping longer expressions available.
  if (span === tokenText && ['助詞', '助動詞', '接続詞', '接尾'].includes(pos)) {
    const grammatical = all.map(group => ({
      ...group,
      entries: group.entries.filter(entry => posAffinity(pos, entry.pos)),
    })).filter(group => group.entries.length)
    if (grammatical.length) return grammatical
  }
  return all
}

function matchingSpans(dict, searchText, pos, lemma, tokenText) {
  const matches = []
  for (const prefix of japanesePrefixes(searchText)) {
    const groups = matchSpan(dict, prefix, pos, lemma, tokenText)
    if (groups.length) matches.push(groups)
  }
  if (!matches.length && lemma && lemma !== searchText && japanese.test(lemma)) {
    const span = tokenText || searchText
    const groups = matchSpan(dict, lemma, pos, lemma, lemma)
    if (groups.length) matches.push(groups.map(g => ({ ...g, span })))
  }
  return matches
}

// Public single-span API retained for callers without paragraph context.
export function buildLookupResults(dict, searchText, pos = null, lemma = null, tokenText = null) {
  return matchingSpans(dict, searchText, pos, lemma, tokenText)[0] ?? []
}

export function analyzeParagraph(tokenizer, text) {
  if (!tokenizer) return []
  let cursor = 0
  return tokenizer.tokenize(text).map(token => {
    const surface = token.surface_form
    const from = text.indexOf(surface, cursor)
    const start = from < 0 ? cursor : from
    cursor = start + surface.length
    return { ...token, start, end: cursor }
  })
}

// Long kana strings sometimes match a totally unrelated kanji reading across
// tokens (e.g. さんが → 参賀). Keep expressions and genuine inflections first.
function preferToken(matches, token, tokens) {
  if (!token || matches.length < 2) return
  const first = matches[0]
  const { span } = first[0]
  if (span.length <= token.surface_form.length) return
  // 彼の is indexed as あの / かの. In 彼の本, かれ is a separate pronoun.
  const possessive = token.pos_detail_1 === '代名詞' && span === token.surface_form + 'の'
  if (!kana.test(span) && !possessive) return
  // Prefer a confirmed verb inflection to an overlong kana homophone.
  let at = -1
  if (token.pos === '動詞' || token.pos === '形容詞') {
    at = matches.findIndex(groups => groups.some(g => g.term === token.basic_form))
  }
  if (at < 0) at = matches.findIndex(groups => groups[0].span === token.surface_form)
  if (at < 1 || first.some(g => g.term === token.basic_form)) return
  // Avoid joining a verb to the following particle (完了する + と), a
  // particle to a verb stem (ここに + いた), or a past ending to the
  // beginning of a loanword (見た + レポート).
  const verbTo = token.pos === '動詞' && token.surface_form === 'する' && span === 'すると'
  const particleI = token.pos === '助詞' && token.surface_form === 'に' && span === 'にい' &&
    tokens.some(t => t.start === token.end && t.pos === '動詞')
  const pastKana = token.pos === '助動詞' && token.surface_form === 'た' && /^た[ァ-ヶ]/u.test(span)
  if (verbTo || particleI || pastKana) {
    matches.unshift(...matches.splice(at, 1))
    return
  }
  const splitsToken = !tokens.some(t => t.end === token.start + span.length)
  const natural = first.some(g => g.entries.some(entry =>
    entry.pos?.includes('exp') || entry.headword === span ||
    entry.senses?.some(sense => sense.misc?.includes('uk'))))
  const literalStem = first.some(g => g.term.length > token.surface_form.length &&
    g.entries.some(entry => entry.headword === g.term &&
      entry.pos?.some(pos => pos === 'vs' || pos === 'aux-v')))
  if (literalStem) return
  if (possessive || splitsToken || !natural || token.pos_detail_1 === '接尾' ||
      (token.pos === '助動詞' && token.surface_form === 'た') ||
      (token.pos === '助詞' && ['が', 'を'].includes(token.surface_form))) {
    matches.unshift(...matches.splice(at, 1))
  }
}

// Each result is a selectable span with one or more dictionary groups. Both
// the popup opens on the first span and offers the others as alternatives.
export function lookupSpans(dict, tokenizer, tap, tokens = analyzeParagraph(tokenizer, tap.paraText ?? tap.text)) {
  const text = tap.paraText ?? tap.text
  const at = tap.hitOffset ?? tap.charOffset ?? 0
  // A group reading aligns to the span as a whole, not one kana per kanji.
  // An explicit move in the popup must still reach each character.
  const base = !tap.exact && tap.ruby?.find(r => r.start <= at && at < r.end)
  const hit = base?.start ?? at
  const token = tokens.find(t => t.start <= hit && t.end > hit)
  const start = tap.exact ? hit : token?.start ?? base?.start ?? tap.charOffset ?? 0

  function scan(offset) {
    const context = token?.start === offset ? token : null
    let pos = context?.pos
    if (context?.pos_detail_1 === '接尾') pos = '接尾'
    if (context?.pos_detail_1 === '非自立' && context.surface_form === 'の') pos = '助詞'
    const lemma = context?.basic_form === '*' ? null : context?.basic_form
    const surface = context?.surface_form ?? tap.text
    const matches = matchingSpans(dict, text.slice(offset), pos, lemma, surface)
    preferToken(matches, context, tokens)
    return matches
  }

  let matches = scan(start)
  let offset = start
  if (start < hit && (!matches.length || start + matches[0][0].span.length <= hit)) {
    // An unknown token can be a whole unsegmented katakana run. Try the
    // actual character under the finger rather than an unrelated prefix.
    const atHit = scan(hit)
    if (atHit.length) {
      matches = atHit
      offset = hit
    }
  }
  if (at > hit && (!matches.length || offset + matches[0][0].span.length <= at)) {
    // A group reading can cover an unknown name or an unindexed spelling.
    // Do not trap every tap on its first, unrelated dictionary fragment.
    return lookupSpans(dict, tokenizer, { ...tap, exact: true }, tokens)
  }

  return { matches, offset, token }
}

function directLookup(dict, tokenizer, tap, tokens) {
  const { matches, offset, token } = lookupSpans(dict, tokenizer, tap, tokens)
  const saved = decisionAt(tap, offset)
  const context = token?.start === offset ? token : null
  return matches.map(groups => {
    const span = groups[0].span
    const selection = selectSense(groups, context, saved, dict.__meta__?.sourceSha256,
      tap.paraText ?? tap.text, offset, tap.words, tap.ruby)
    const name = token?.pos_detail_1 === '固有名詞' && token.pos_detail_2 === '人名' &&
      token.reading && span.length <= token.surface_form.length
      ? { text: token.surface_form, reading: printedReading(tap.ruby, token.start, token.surface_form) ?? token.reading } : null
    return { span, offset, ...selection, name }
  })
}

// When a tap is inside a compound, offer the enclosing dictionary entry
// first. Require a matching grammatical construction and an intact token
// boundary. A longer title or a stray kana match is insufficient.
function enclosingExpression(dict, tokenizer, tap, tokens, start) {
  const index = tokens.findIndex(t => t.start === start)
  if (index <= 0) return null
  const token = tokens[index]
  const prior = tokens[index - 1]
  const verb = token.pos === '動詞' && token.pos_detail_1 === '自立'
  const compound = verb && prior.pos === '動詞' && prior.pos_detail_1 === '自立' &&
    prior.conjugated_form?.startsWith('連用')
  const expression = verb && prior.pos === '助詞' && prior.pos_detail_1 === '格助詞' &&
    tokens[index - 2]?.pos === '名詞'
  const negative = token.surface_form === 'は' && prior.surface_form === 'に' &&
    ['事', 'こと'].includes(tokens[index - 2]?.surface_form) && tokens[index - 3]?.basic_form === 'ない'
  if (!compound && !expression && !negative) return null

  const earlier = tokens[index - (compound ? 1 : expression ? 2 : 3)]
  const [parent] = directLookup(dict, tokenizer, { ...tap, exact: true, hitOffset: earlier.start }, tokens)
  if (!parent) return null
  const end = parent.offset + parent.span.length
  if (end < token.end || !tokens.some(t => t.end === end)) return null
  const valid = parent.groups.some(group => {
    if (!compound) return group.entries.some(e => e.pos?.includes('exp'))
    return group.term.startsWith(prior.surface_form) && group.term !== prior.basic_form &&
      /\p{Script=Han}/u.test(group.term) && group.entries.some(e => e.pos?.some(pos => pos.startsWith('v')))
  })
  return valid ? parent : null
}

function lookupRow(dict, tokenizer, tap, tokens = analyzeParagraph(tokenizer, tap.paraText ?? tap.text)) {
  const matches = directLookup(dict, tokenizer, tap, tokens)
  if (!matches.length || tap.manual || tap.exact) return matches
  const parent = enclosingExpression(dict, tokenizer, tap, tokens, matches[0].offset)
  if (!parent || matches.some(m => m.span === parent.span)) return matches
  // A constituent can have a high score for an irrelevant standalone
  // meaning. Keep its definitions selectable without endorsing that guess.
  return [parent, ...directLookup(dict, tokenizer, { ...tap, manual: true }, tokens)]
}

function crossesBreak(match, tokens, hit, part) {
  if (!match) return false
  const { offset, span, groups } = match
  const end = offset + span.length
  if (offset > hit || end <= hit || (offset >= part.start && end <= part.start + part.text.length)) return false
  if (!tokens.length) return true

  // Avoid turning ない + し into a reading of 乃至 or stopping halfway
  // through the next token. Allow real compounds and verb inflections.
  const token = tokens.find(t => t.start === offset)
  if (token?.end === end) return true
  if (!tokens.some(t => t.end === end)) return false
  const { term, entries } = groups[0]
  return /\p{Script=Han}/u.test(span) || entries[0].headword === span ||
    (['名詞', '動詞', '形容詞', '副詞'].includes(token?.pos) && token.basic_form === term)
}

// A kana adjective can be split into unrelated tokens even after the
// columns are joined (ほ / がら / か). Require a single common dictionary
// entry across the break and the expected な + noun immediately after it.
function wrappedAdjective(dict, tokenizer, tap, tokens, part, hit) {
  const i = tokens.findIndex(t => t.start > hit && t.surface_form === 'な')
  if (i < 0 || tokens[i + 1]?.pos !== '名詞') return null
  const end = tokens[i].start
  for (const { start } of tokens) {
    if (start > hit || end - start < 4) break
    if (end - start > maxPrefix || (start >= part.start && end <= part.start + part.text.length)) continue
    const term = tap.paraText.slice(start, end)
    if (!/^[ぁ-ゖー]+$/u.test(term)) continue
    const records = recordsForTerm(dict, term)
    if (records.length !== 1 || !records[0].common || !records[0].pos?.includes('adj-na')) continue
    return directLookup(dict, tokenizer, { ...tap, exact: true, hitOffset: start }, tokens)
      .find(m => m.span === term)
  }
  return null
}

export function lookupTap(dict, tokenizer, tap, tokens) {
  const hit = tap.hitOffset ?? tap.charOffset ?? 0
  const part = tap.parts?.findLast(p => p.start <= hit)
  if (!part || tap.manual) return lookupRow(dict, tokenizer, tap, tokens)

  // A new wrap may improve a split word. Never let a different tokenizer
  // context displace previously scored words elsewhere in either paragraph.
  // UTF-16 offsets can take two units per character.
  const end = part.start + part.text.length
  if ((part.start && hit - part.start < maxPrefix * 2) ||
      (end < tap.paraText.length && end - hit <= maxPrefix * 2)) {
    tokens ??= analyzeParagraph(tokenizer, tap.paraText)
    const joined = lookupRow(dict, tokenizer, tap, tokens)
    if (!tap.exact) {
      const adjective = wrappedAdjective(dict, tokenizer, tap, tokens, part, hit)
      if (adjective) return [adjective, ...joined.filter(m => m.span !== adjective.span)]
      // 今日 + は is normally a topic, even though 今日は is also a greeting.
      if (joined[0]?.groups[0].entries[0].pos?.includes('int')) {
        const noun = tokens.find(t => t.start === joined[0].offset && t.pos === '名詞')
        const match = joined.find(m => m.span === noun?.surface_form)
        if (crossesBreak(match, tokens, hit, part)) return [match, ...joined.filter(m => m !== match)]
      }
    }
    if (crossesBreak(joined[0], tokens, hit, part)) return joined
  }

  const original = lookupRow(dict, tokenizer, {
    ...tap, paraText: part.text, words: part.words, ruby: part.ruby,
    hitOffset: hit - part.start, charOffset: tap.charOffset - part.start,
  })
  return original.map(m => ({ ...m, offset: m.offset + part.start }))
}
