#!/usr/bin/env node
// Emit one JSON record per ambiguous tap, in reading order. Stream to a
// private temporary file so long books don't require a single huge string.
import fs from 'node:fs'
import { fileURLToPath } from 'node:url'
import { once } from 'node:events'
import path from 'node:path'
import kuromoji from 'kuromoji'
import { analyzeParagraph, lookupSpans } from '../src/utils/readerLookup.js'
import { eligibleSenseIds, rubyEvidence } from '../src/utils/senseGrammar.js'
import { LOOKUP_VERSION, SENSE_MODEL, passageAt, senseKey } from '../src/utils/senseSelection.js'
import { readingParagraphs } from '../src/utils/ocrTap.js'
import { applyOcrCorrections } from '../src/utils/ocrCorrections.js'

function candidateText(entry, sense) {
  const readings = entry.readings?.join('、') ?? entry.reading
  const head = readings ? `${entry.headword}【${readings}】` : entry.headword
  const tags = [...new Set([...(sense.pos ?? entry.pos ?? []), ...(sense.misc ?? []),
    ...(sense.field ?? []), ...(sense.dialect ?? [])])]
  return [head, tags.length && '(' + tags.join(', ') + ')', sense.glosses.join('; '),
    sense.info?.join('; ')].filter(Boolean).join(' ')
}

function hints(tokens, offset, span, alternatives) {
  const parts = tokens.filter(t => t.start >= offset && t.end <= offset + span.length)
  if (!parts.length || parts.map(t => t.surface_form).join('') !== span) return {}
  return {
    reading: alternatives ? undefined : parts.map(t => t.reading && t.reading !== '*' ? t.reading : t.surface_form).join(''),
    pos: parts.map(t => [t.pos, t.pos_detail_1].filter(x => x && x !== '*').join(' ')).join(' + '),
  }
}

export function* occurrences(ocr, dict, tokenizer) {
  const dictionary = dict.__meta__?.sourceSha256
  if (!dictionary) throw new Error('Use the versioned JMdict dictionary with a source SHA-256.')
  const pages = applyOcrCorrections(ocr.filename, ocr.pages)
  for (const [pageIndex, page] of pages.entries()) {
    // Corrections can elide duplicate boxes. Match the original by position
    // object (preserved by applyOcrCorrections), never by repeated text.
    const indices = new Map()
    if (page !== ocr.pages[pageIndex]) {
      for (const block of ocr.pages[pageIndex].blocks) {
        for (const para of block.paragraphs) {
          para.words.forEach((w, i) => indices.set(w.bounding_box, i))
        }
      }
    }
    for (const { text, words, ruby } of readingParagraphs(page)) {
      const tokens = analyzeParagraph(tokenizer, text)
      const seen = new Set()
      for (const { word, charOffset } of words) {
        let hit = charOffset
        for (const ch of word.text) {
          const hitOffset = hit
          hit += ch.length
          const { matches, offset, token } = lookupSpans(dict, tokenizer,
            { text: word.text, paraText: text, charOffset, hitOffset, ruby }, tokens)
          if (!matches.length || seen.has(offset)) continue
          seen.add(offset)
          const groups = matches[0]
          const target = groups[0].span
          const printed = rubyEvidence(groups, ruby, offset)
          const ids = eligibleSenseIds(groups, token?.start === offset ? token : null, printed)
          if (ids.size < 2) continue
          const origin = words.findLast(w => w.charOffset <= offset)
          const candidates = new Map()
          for (const { entries } of groups) for (const entry of entries) {
            for (const sense of entry.senses ?? []) {
              if (ids.has(sense.id)) candidates.set(sense.id, candidateText(entry, sense))
            }
          }
          const passage = passageAt(text, offset, words)
          yield {
            pageIndex, blockIndex: origin.blockIndex, paragraphIndex: origin.paragraphIndex,
            wordIndex: indices.get(origin.word.bounding_box) ?? origin.wordIndex,
            wordOffset: offset - origin.charOffset, ...passage,
            target, ...hints(tokens, offset, target, groups.filter(g =>
              g.entries.some(e => e.senses?.some(s => ids.has(s.id)))).length > 1),
            ...(printed && { reading: printed.reading }),
            key: senseKey(dictionary, passage.context, passage.charOffset, target, ids, printed?.reading),
            candidates: [...candidates].map(([id, text]) => ({ id, text })),
          }
        }
      }
    }
  }
}

async function main() {
  const [ocrPath, dictPath, outputPath] = process.argv.slice(2)
  if (!outputPath) throw new Error('Expected OCR_JSON DICT_JSON OUTPUT_JSONL')
  const ocr = JSON.parse(fs.readFileSync(ocrPath, 'utf8'))
  const dict = JSON.parse(fs.readFileSync(dictPath, 'utf8'))
  const dicPath = fileURLToPath(new URL('../public/kuromoji', import.meta.url))
  const tokenizer = await new Promise((resolve, reject) => {
    kuromoji.builder({ dicPath }).build((error, t) => error ? reject(error) : resolve(t))
  })
  const out = fs.createWriteStream(outputPath, { flags: 'wx', mode: 0o600 })
  out.write(JSON.stringify({ lookupVersion: LOOKUP_VERSION, model: SENSE_MODEL,
    dictionarySha256: dict.__meta__.sourceSha256 }) + '\n')
  let count = 0
  for (const item of occurrences(ocr, dict, tokenizer)) {
    if (!out.write(JSON.stringify(item) + '\n')) await once(out, 'drain')
    count++
  }
  out.end()
  await once(out, 'finish')
  console.log(`Prepared ${count} ambiguous locations for ${ocr.filename}.`)
}

if (process.argv[1] && fileURLToPath(import.meta.url) === path.resolve(process.argv[1])) await main()
