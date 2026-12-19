#!/usr/bin/env node
// Replay every stored decision through the offline reader. This verifies
// routing and presentation. It cannot establish semantic correctness.
import fs from 'node:fs'
import { fileURLToPath } from 'node:url'
import kuromoji from 'kuromoji'
import { parseOcrJson } from '../src/utils/r2.js'
import { applyOcrCorrections } from '../src/utils/ocrCorrections.js'
import { analyzeParagraph, lookupTap } from '../src/utils/readerLookup.js'
import { readingParagraphs } from '../src/utils/ocrTap.js'
import { LOOKUP_VERSION } from '../src/utils/senseSelection.js'

const json = process.argv.includes('--json')
const [file, dictionaryFile = fileURLToPath(new URL('../public/dict/jmdict.json', import.meta.url))] =
  process.argv.slice(2).filter(arg => arg !== '--json')
if (!file) throw new Error('Usage: node scripts/audit_senses.js BOOK.json [DICT_JSON] [--json]')
const dict = JSON.parse(fs.readFileSync(dictionaryFile, 'utf8'))
const raw = JSON.parse(fs.readFileSync(file, 'utf8'))
const book = parseOcrJson(raw.filename, raw)
if (json && (book.senseReranker?.lookupVersion !== LOOKUP_VERSION ||
    book.senseReranker.dictionarySha256 !== dict.__meta__?.sourceSha256)) {
  throw new Error('Jev metadata does not match the offline reader and dictionary.')
}
const dicPath = fileURLToPath(new URL('../public/kuromoji', import.meta.url))
const tokenizer = await new Promise((resolve, reject) => {
  kuromoji.builder({ dicPath }).build((err, t) => err ? reject(err) : resolve(t))
})
const totals = { decisions: 0, insideBoxes: 0, starred: 0, abstained: 0, uncertain: 0, rejected: 0 }
const pages = applyOcrCorrections(raw.filename, book.pages)
for (const [index, page] of pages.entries()) {
  for (const { words, text, ruby } of readingParagraphs(page)) {
    const tokens = analyzeParagraph(tokenizer, text)
    for (const { word, charOffset } of words) {
      for (const [relative, saved] of Object.entries({ 0: word.sense_ranking, ...word.sense_rankings })) {
        if (!saved) continue
        const hitOffset = charOffset + Number(relative)
        const [match] = lookupTap(dict, tokenizer, {
          text: word.text, paraText: text, words, charOffset, hitOffset, ruby, exact: true,
        }, tokens)
        totals.decisions++
        if (hitOffset !== charOffset) totals.insideBoxes++
        const winner = match?.groups[0].entries[0]?.contextualSenseId
        if (match?.ranking !== saved || (match.uncertain ? !!winner : winner !== saved.id)) {
          if (totals.rejected++ < 5) console.warn('Unmatched decision on page', index + 1, 'at', hitOffset)
        } else if (winner) totals.starred++
        else if (!saved.id) totals.abstained++
        else totals.uncertain++
      }
    }
  }
}
if (json) console.log(JSON.stringify({ ...totals, expected: book.senseReranker.occurrenceCount }))
else console.log(totals)
if (totals.rejected || totals.decisions !== book.senseReranker?.occurrenceCount) process.exitCode = 1
