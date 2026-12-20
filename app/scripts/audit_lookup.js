#!/usr/bin/env node
// Run from app/ with a local cached or downloaded OCR JSON. Does not upload
// text, modify source files, or require the optional ML model.
import fs from 'node:fs'
import process from 'node:process'
import kuromoji from 'kuromoji'
import { analyzeParagraph, lookupTap } from '../src/utils/readerLookup.js'
import { hitTest, pageTargets, lookupParagraphs } from '../src/utils/ocrTap.js'
import { applyOcrCorrections } from '../src/utils/ocrCorrections.js'
import { parseOcrJson } from '../src/utils/r2.js'
import { bookReadings } from '../src/utils/bookReadings.js'

const json = process.argv.includes('--json')
const [path, dictPath = 'public/dict/jmdict.json'] = process.argv.slice(2).filter(arg => arg !== '--json')
if (!path) throw new Error('Usage: node scripts/audit_lookup.js OCR_JSON [DICT_JSON] [--json]')
const ocr = JSON.parse(fs.readFileSync(path, 'utf8'))
// Pipeline checks exercise the actual offline importer, including ruby offsets.
if (json) ocr.pages = parseOcrJson(ocr.filename, ocr).pages
const dict = JSON.parse(fs.readFileSync(dictPath, 'utf8'))
const tokenizer = await new Promise((resolve, reject) => {
  kuromoji.builder({ dicPath: 'public/kuromoji' }).build((err, t) => err ? reject(err) : resolve(t))
})

const pages = applyOcrCorrections(ocr.filename, ocr.pages)
const readings = bookReadings(pages)
const stats = {
  pages: pages.length, correctedPages: 0, boxes: 0, misdirectedCenters: 0,
  rubyBoxes: 0, misdirectedRubyCenters: 0,
  japaneseBoxes: 0, noMatch: 0, readingOnly: 0, ambiguous: 0, compatible: 0, starred: 0,
  knownTokens: 0, firstEntry: 0, anyEntry: 0,
}
const misses = new Map()
const misdirectedPages = []
let misdirectedJapaneseCenters = 0
const japanese = /[\p{Script=Han}\p{Script=Katakana}\p{Script=Hiragana}]/u
const lexical = new Set(['名詞', '動詞', '形容詞', '副詞', '連体詞'])
for (const [i, page] of pages.entries()) {
  if (page !== ocr.pages[i]) stats.correctedPages++
  const { misdirectedCenters, misdirectedRubyCenters } = stats
  const targets = pageTargets(page)
  const scale = 300 / page?.height // 300 CSS pixels of vertical reading space
  for (const { word, words, charOffset, annotation } of targets) {
    const { x, y, w, h } = (annotation ?? word).bounding_box
    const tap = hitTest(targets, x + w / 2, y + h / 2, scale, scale)
    if (annotation) {
      stats.rubyBoxes++
      if (tap?.words !== words || tap.hitOffset !== annotation.start) stats.misdirectedRubyCenters++
      continue
    }
    stats.boxes++
    if (tap?.words !== words || tap?.charOffset !== charOffset) {
      stats.misdirectedCenters++
      if (japanese.test(word.text)) misdirectedJapaneseCenters++
    }
  }
  if (misdirectedCenters !== stats.misdirectedCenters || misdirectedRubyCenters !== stats.misdirectedRubyCenters) {
    misdirectedPages.push({ page: i + 1, boxes: stats.misdirectedCenters - misdirectedCenters,
      ruby: stats.misdirectedRubyCenters - misdirectedRubyCenters })
  }

  for (const para of lookupParagraphs(page)) {
    const { words, ruby } = para
    const tokens = analyzeParagraph(tokenizer, para.text)
    const results = new Map()
    function scan(start) {
      if (results.has(start)) return results.get(start)
      const origin = words.findLast(w => w.charOffset <= start)
      if (!origin) return []
      const { word, charOffset } = origin
      const matches = lookupTap(dict, tokenizer, {
        text: word.text, charOffset, hitOffset: start, words, ruby, paraText: para.text,
        senseRanking: word.sense_ranking, parts: para.parts, bookReadings: readings,
      }, tokens)
      results.set(start, matches)
      return matches
    }

    for (const { word, charOffset } of words) {
      if (!japanese.test(word.text)) continue
      stats.japaneseBoxes++
      const [best] = scan(charOffset)
      if (!best) {
        stats.noMatch++
        misses.set(word.text, (misses.get(word.text) ?? 0) + 1)
        continue
      }
      const entries = best.groups.flatMap(g => g.entries)
      if (!entries.length && best.name) stats.readingOnly++
      if (entries.flatMap(e => e.senses ?? []).length > 1) stats.ambiguous++
      if (best.ranking) stats.compatible++
      if (entries[0]?.contextualSenseId) stats.starred++
    }

    // A known lemma is a coverage probe, not a human label for the right
    // meaning. A longer expression can legitimately beat a shorter word.
    for (const token of tokens) {
      const ids = dict.terms[token.basic_form]
      if (!lexical.has(token.pos) || !ids || !japanese.test(token.surface_form)) continue
      stats.knownTokens++
      const matches = scan(token.start)
      if (ids.includes(matches[0]?.groups[0]?.entries[0].id)) stats.firstEntry++
      if (matches.some(m => m.groups.some(g => g.entries.some(e => ids.includes(e.id))))) stats.anyEntry++
    }
  }
}
const topMisses = [...misses].sort((a, b) => b[1] - a[1]).slice(0, 20)
if (json) console.log(JSON.stringify({ ...stats, misdirectedPages, misdirectedJapaneseCenters, topMisses }))
else {
  console.log(stats)
  console.log('Most frequent unmatched boxes', topMisses)
}
