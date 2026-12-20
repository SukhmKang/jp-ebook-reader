import assert from 'node:assert/strict'
import { existsSync, readFileSync } from 'node:fs'
import test from 'node:test'
import { fileURLToPath } from 'node:url'
import kuromoji from 'kuromoji'
import { analyzeParagraph, lookupSpans, lookupTap } from '../src/utils/readerLookup.js'
import { eligibleSenseIds, orderByGrammar } from '../src/utils/senseGrammar.js'

const sense = (id, ...pos) => ({ id, pos, glosses: [id, 'meaning'] })
const entry = (headword, reading, ...senses) => ({ headword, readings: [reading], senses })

test('a kana inflection can promote a noninitial auxiliary sense without changing the dictionary', () => {
  const groups = [
    { span: 'いた', term: 'いた', entries: [entry('板', 'いた', sense('board', 'n'))] },
    { span: 'いた', term: 'いる', entries: [
      entry('射る', 'いる', sense('shoot', 'v1')),
      entry('居る', 'いる', sense('exist', 'v1'), sense('progressive', 'aux-v', 'v1'),
        sense('result', 'aux-v', 'v1')),
    ] },
  ]
  const token = {
    surface_form: 'い', basic_form: 'いる', pos: '動詞', pos_detail_1: '非自立',
    conjugated_type: '一段', reading: 'イ',
  }
  const before = structuredClone(groups)
  const ranked = orderByGrammar(groups, token)
  const allowed = new Set(['progressive', 'result'])
  assert.deepEqual(eligibleSenseIds(groups, token), allowed)
  assert.deepEqual(eligibleSenseIds(ranked, token), allowed)
  assert.deepEqual(ranked.map(g => g.term), ['いる', 'いた'])
  assert.deepEqual(ranked[0].entries.map(e => e.headword), ['居る', '射る'])
  assert.deepEqual(ranked[0].entries[0].meanings, ['progressive; meaning', 'result; meaning', 'exist; meaning'])
  assert.deepEqual(groups, before)
})

test('exact kanji readings and orthographic restrictions apply to each sense separately', () => {
  const groups = [{ term: '人', span: '人', entries: [
    entry('人', 'じん', sense('suffix', 'suf')),
    { readings: ['にん', 'ひと'], senses: [
      { ...sense('counter', 'ctr'), appliesToKana: ['にん'] },
      { ...sense('person', 'n'), appliesToKana: ['ひと'] },
      { ...sense('other spelling', 'n'), appliesToKanji: ['他'] },
      sense('others', 'n'),
    ] },
  ] }]
  const token = { surface_form: '人', pos: '名詞', reading: 'ヒト' }
  const ranked = orderByGrammar(groups, token)
  assert.equal(ranked[0].entries[0].senses[0].id, 'person')
  assert.deepEqual(eligibleSenseIds(groups, token), new Set(['person', 'others']))
  assert.deepEqual(eligibleSenseIds(groups, null), new Set(['suffix', 'counter', 'person', 'other spelling', 'others']))
  assert.deepEqual(orderByGrammar(groups, null), groups)
})

test('do not assume the first token describes a whole expression or a name fragment', () => {
  const groups = [{ term: '話をする', span: '話をする', entries: [
    entry('話をする', 'はなしをする', sense('discuss', 'exp'), sense('chat', 'vs-i')),
  ] }]
  const token = { surface_form: '話', basic_form: '話', pos: '名詞', reading: 'ハナシ' }
  assert.deepEqual(eligibleSenseIds(groups, token), new Set(['discuss', 'chat']))
  const name = { surface_form: '直子', pos_detail_1: '固有名詞', pos_detail_2: '人名' }
  const fragment = [{ term: '直', span: '直', entries: [entry('直', 'じき', sense('soon', 'adv'))] }]
  assert.deepEqual(eligibleSenseIds(fragment, name), new Set())
  assert.equal(orderByGrammar(fragment, name)[0].entries[0].headword, '直')
})

test('conjugation distinguishes する, past だ, copular だ, and case particles', () => {
  function idFor(span, pos, conjugated_type, entries) {
    const token = { surface_form: span, basic_form: span, pos, conjugated_type }
    return [...eligibleSenseIds([{ term: span, span, entries }], token)]
  }
  const suru = [entry('刷る', 'する', sense('print', 'v5r')), entry('為る', 'する', sense('do', 'vs-i'))]
  assert.deepEqual(idFor('する', '動詞', 'サ変・スル', suru), ['do'])
  const da = [entry('だ', 'だ', sense('is', 'aux-v', 'cop')), entry('た', 'だ', sense('did', 'aux-v'))]
  assert.deepEqual(idFor('だ', '助動詞', '特殊・タ', da), ['did'])
  assert.deepEqual(idFor('だ', '助動詞', '特殊・ダ', da), ['is'])
  const ga = [entry('蛾', 'が', sense('moth', 'n')), entry('が', 'が', sense('subject', 'prt'))]
  assert.deepEqual(idFor('が', '助詞', '*', ga), ['subject'])
})

const dictPath = new URL('../public/dict/jmdict.json', import.meta.url)
test('real Kuromoji and JMdict distinguish lexical, auxiliary, suffix and counter uses', {
  skip: existsSync(dictPath) ? false : 'JMdict is an optional local build artifact',
}, async () => {
  const dict = JSON.parse(readFileSync(dictPath, 'utf8'))
  const tokenizer = await new Promise((resolve, reject) => {
    const dicPath = fileURLToPath(new URL('../public/kuromoji', import.meta.url))
    kuromoji.builder({ dicPath }).build((err, t) => err ? reject(err) : resolve(t))
  })
  function lookup(marked) {
    const text = marked.replace('|', '')
    const tokens = analyzeParagraph(tokenizer, text)
    const tap = { paraText: text, hitOffset: marked.indexOf('|') }
    return lookupSpans(dict, tokenizer, tap, tokens)
  }
  for (const [marked, span, expected] of [
    ['絵を描いた|そうです。', 'そうです', '2837492:2'],
    ['明日は雨だ|そうだ。', 'そうだ', '1006650:2'],
    ['雨が降る|そうです。', 'そうです', '2837492:2'],
    ['雨が降り|そうです。', 'そう', '1006610:1'],
    ['悲し|そうに言う', 'そう', '1006610:1'],
    ['言いた|そうに見えた。', 'そう', '1006610:1'],
    ['|そうだ、思い出した。', 'そうだ', '1006650:1'],
    ['|そうです。', 'そうです', '2837492:1'],
    ['|そう思う。', 'そう', '2137720:1'],
  ]) {
    const paraText = marked.replace('|', '')
    for (const hitOffset of [marked.indexOf('|'), marked.indexOf('|') + 1]) {
      const [match] = lookupTap(dict, tokenizer, { paraText, hitOffset })
      assert.equal(match.span, span, marked)
      const entry = match.groups[0].entries[0]
      assert.equal(entry.senses[0].id, expected, marked)
      assert.equal(entry.contextualSenseId, undefined)
    }
  }
  for (const [marked, expected] of [
    ['|そうしてくれ。', 'そうする'], ['|そんな気がする。', 'そんな'],
    ['奇妙|な気がする。', 'だ'], ['夢の|ような気持ち。', 'ような'],
    ['見|た気がした。', 'た'], ['|元気だ。', '元気'], ['|悲し気な顔', '悲しい'],
  ]) {
    const [match] = lookupTap(dict, tokenizer, { paraText: marked.replace('|', ''), hitOffset: marked.indexOf('|') })
    assert.equal(match.groups[0].term, expected, marked)
  }
  for (const [marked, expected, alternative] of [
    ['着地を完了|すると禁煙', 'する', 'すると'], ['|すると彼は', 'すると', 'する'],
    ['ここ|にいた', 'に', 'にい'], ['|にいさん', 'にいさん', 'にい'],
    ['ちゃんとし|たレストラン', 'た', 'たレ'], ['つるつるとし|たガラスの', 'た', 'たガラス'],
    ['見|たかった', 'たかった', 'た'], ['見|たら', 'たら', 'た'],
  ]) {
    const { matches } = lookup(marked)
    assert.equal(matches[0][0].span, expected, marked)
    assert.ok(matches.some(groups => groups[0].span === alternative), marked)
  }
  for (const [marked, expected] of [
    ['|人の姿', '1580640:1'], ['アメリカ|人。', '1366410:1'], ['三|人でした', '2149890:1'],
    ['座って|いた。', '1577980:3'], ['移動して|いる', '1577980:3'], ['猫が|いる。', '1577980:1'],
    ['食べ|た。', '2654250:1'], ['揺れ|なかった。', '2257550:1'], ['目|が痛い。', '2028930:1'], ['完了|する。', '1157170:1'],
    ['完了|した。', '1157170:1'], ['食べ|ない。', '2257550:1'], ['本を読ん|だ。', '2654250:1'],
    ['学生|だ。', '2089020:1'], ['駅|で待つ。', '2028980:1'], ['読ん|で。', '2654270:1'],
  ]) {
    const { matches: [groups], token } = lookup(marked)
    const top = orderByGrammar(groups, token)[0].entries[0].senses[0]
    assert.equal(top.id, expected, marked)
    const eligible = eligibleSenseIds(groups, token)
    assert.ok(eligible.has(expected), marked)
    if (expected === '1577980:3') assert.deepEqual(eligible, new Set(['1577980:3', '1577980:4']))
    if (expected === '1580640:1' || expected === '1157170:1') {
      assert.ok([...eligible].every(id => id.split(':')[0] === expected.split(':')[0]), marked)
    }
  }

  for (const [marked, phrase, alternative] of [
    ['親切でやさしいし、よく気が|つくし、しっかりしてるし、', '気がつく', 'つく'],
    ['僕には全然思い|だせない。', '思いだせない', 'だせ'],
    ['寝ないことに|は困る。', 'ないことには', 'は'],
    ['風に|吹かれて', '吹かれて', null],
  ]) {
    const text = marked.replace('|', '')
    const tap = { paraText: text, charOffset: marked.indexOf('|') }
    const matches = lookupTap(dict, tokenizer, tap)
    assert.equal(matches[0].span, phrase)
    if (alternative) {
      assert.ok(matches.some(m => m.span.startsWith(alternative)))
      assert.ok(lookupTap(dict, tokenizer, { ...tap, exact: true })[0].span.startsWith(alternative))
    }
  }
})
