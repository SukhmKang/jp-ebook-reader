"""Local, deterministic gates for Reading. No Anki or network writes."""
from collections import defaultdict
import re

from anki_profile import KANJI, WORD
from lexicon import norm


def merge(logs):
    """Latest revision per device and popup. A veto from either device wins."""
    groups = defaultdict(list)
    excluded = set()
    for device, log in enumerate(logs):
        latest = {}
        for row in log['rows']:
            if row['rev'] > latest.get(row['id'], {}).get('rev', 0):
                latest[row['id']] = row
        for uid, row in latest.items():
            value = row['value']
            if uid.startswith('exclude:'):
                if value:
                    excluded.add(uid[8:])
                continue
            if (not value or value['ms'] < 1000 or value['manual'] or value['name']
                    or (value['explain'] and not value['expanded'])):
                continue
            word, reading = value['term'], value['reading']
            if (not WORD.fullmatch(word) or not KANJI.search(word) or not KANJI.search(value['surface'])
                    or not WORD.fullmatch(reading) or value['key'] != word + '|' + reading
                    or not value['book'] or not value['page']):
                continue
            groups[value['key']].append({**value, 'id': f'{device}-{uid}', 'rev': row['rev']})
    for events in groups.values():
        events.sort(key=lambda e: e['at'], reverse=True)
    return groups, excluded


def needed(rank):
    if not rank:
        return 2
    return 3 if rank <= 2000 else 2 if rank <= 5000 else 1


class Gates:
    def __init__(self, lex, snapshot, excluded, imported):
        self.lex = lex
        self.reviewed = set(snapshot['kanji'])
        self.known = set(map(norm, snapshot['known']))
        self.existing = self.known | set(map(norm, snapshot['existing'])) | set(imported)
        self.excluded = excluded

    def allowed(self, key, surface):
        term, reading = key.split('|')
        entry = self.lex.get(key)
        if not entry or not KANJI.search(term) or not KANJI.search(surface):
            return False
        spellings = entry['variants'] | {term, norm(surface)}
        if len(reading) >= 3:
            spellings.add(reading)
        return (not (self.existing & spellings)
                and not any(w+'|'+reading in self.excluded for w in spellings)
                and set(KANJI.findall(term + surface)) <= self.reviewed)

    def claim(self, key):
        self.existing.update(self.lex.get(key)['variants'])


def alternatives(lex, key, event):
    """Offer real JMdict forms spanning this tap, including inflected suffixes.

    The entire marked surface must be covered. Return (key, printed span,
    left extension, right extension), never a model-generated spelling.
    """
    term, reading = key.split('|')
    surface = event['surface']
    before, after = event['sentence'].split('【'+surface+'】')
    choices = {}
    if surface == term:
        for ending, printed in event.get('endings', []):
            if not after.startswith(printed):
                continue
            for lookup, rd in lex.compounds(term, reading + ending):
                if KANJI.search(lookup[len(term):]):
                    other = lookup + '|' + rd
                    choices[other] = (other, surface + printed, 0, len(printed))
    for left in range(min(6, len(before))+1):
        lead = before[len(before)-left:]
        for right in range(min(8, len(after))+1):
            tail = after[:right]
            printed = lead + surface + tail
            if not WORD.fullmatch(printed):
                continue
            # A prefix can complete a deinflected lemma, e.g. 感情 + 移入した.
            variants = [printed]
            if not right:
                variants.append(lead+term)
            if printed.endswith('した'):
                variants.extend([printed[:-2]+'す', printed[:-2]+'する'])
            if printed.endswith(('た', 'て', 'な', 'れ', 'ま')):
                variants.append(printed[:-1]+'る')
            for lookup in dict.fromkeys(variants):
                for rd in lex.entries(lookup):
                    other = lookup+'|'+rd
                    if (other == key or not KANJI.search(lookup) or other in choices
                            or (lookup != printed and not left and not right)):
                        continue
                    choices[other] = (other, printed, left, right)
    return sorted(choices.values(), key=lambda x: len(x[1]), reverse=True)[:5]


def enlarge(event, option):
    key, spelling, left, right = option
    def mark(s):
        before, after = s.split('【'+event['surface']+'】')
        if left > len(before) or right > len(after) or before[len(before)-left:] + event['surface'] + after[:right] != spelling:
            raise ValueError('Correction crosses the passage boundary')
        return before[:len(before)-left]+'【'+spelling+'】'+after[right:]
    return {**event, 'surface': spelling, 'key': key, 'text': mark(event['text']),
            'sentence': mark(event['sentence']), 'sense': ''}


def make_card(key, meaning, event):
    term, reading = key.split('|')
    if '【'+event['surface']+'】' not in event['sentence']:
        raise ValueError('Missing selected text')
    return dict(term=term, reading=reading, meaning=meaning, surface=event['surface'],
                sentence=event['sentence'], book=event['book'].replace('_', ' '), page=event['page'])


def choose(gates, judge, key, events, *, repair=True):
    """Only two agreeing votes can select a word. Re-run all gates after a repair."""
    exact = [e for e in events if e.get('quality') == 'exact' and gates.allowed(key, e['surface'])]
    if not exact:
        return None
    primary = exact[0]
    rank = gates.lex.rank(key, primary['manga'])
    days = len({e['day'] for e in exact})
    if days < needed(rank):
        return None
    term, reading = key.split('|')
    entry = gates.lex.get(key)
    senses = entry['senses'][:10]
    if not senses:
        return None
    choices = alternatives(gates.lex, key, primary) if repair else []
    labels = [k.replace('|', ' / ')+' — '+gates.lex.get(k)['senses'][0][:110] for k, *_ in choices]
    passages = list(dict.fromkeys(e['text'] for e in exact))[:2]
    related = [term[:i] for i in range(2, len(term)) if term[:i] in gates.known]
    facts = {
        'reviewedKanjiCount': len(gates.reviewed), 'matureVocabularyCount': len(gates.known),
        'target': term, 'reading': reading, 'meanings': senses,
        'examples': passages, 'frequencyRank': rank, 'days': days,
        'passages': len(set((e['book'], e['page']) for e in exact)),
        'expandedDefinition': any(e['expanded'] for e in exact),
        'alreadyKnownComponents': related[:2], 'duplicate': False,
    }
    decision, sense = judge.decide(facts, labels, senses)
    if decision == 'add' and sense in senses:
        gates.claim(key)
        return make_card(key, sense, primary)
    if repair and re.fullmatch(r'r[0-9]+', decision):
        option = choices[int(decision[1:])]
        # Don't transfer the old frequency or unrelated days onto the new form.
        try:
            corrected = enlarge(primary, option)
        except ValueError:
            # The two excerpt lengths can clip the compound differently.
            return None
        return choose(gates, judge, option[0], [corrected], repair=False)
    return None
