"""Owner-scoped retrieval. Only projected text leaves this module for the chat."""
import json
import re
from nova_core.console import diagnostic

# Small E5 cosine gaps are common even for unrelated questions. Combine cues.
PERSONAL = re.compile(r"\b(?:io|mio|mia|miei|mie|mi|me|ho|avevo|sono stato|vorrei|ricordi|"
                      r"sto|so|my|mine|do i|\w+erò|\w+irò|avrò)\b", re.I)
# Italian often omits the subject. Treat a likely first-person verb in a
# question as a weak cue, excluding common impersonal constructions.
QUESTION = re.compile(r"\b(?:che|chi|cosa|quale|quali|quanto|quanti|quando|dove|come|perché)\b", re.I)
IMPERSONAL = re.compile(r"\b(?:si|è|sono|ha|hanno|fa|significa|funziona)\b", re.I)
FOLLOW = re.compile(r"^(?:e\b|anche\b|invece\b|allora\b|quell\w*\b|tra\b|fra\b|and\b|what about\b)", re.I)
COUNT = re.compile(r"\b(?:quant[ie]|numero (?:di|dei|delle))\s+(?:(?:i|le|miei|mie|altri|altre)\s+)*"
                   r"(ricordi|preferenze|memorie|gusti)\b", re.I)
SMALL = {'ciao','grazie','grazie mille','sì','si','no','ok','okay','va bene','certo','confermo',
         'perfetto','buongiorno','buonasera','arrivederci','salve','thanks','yes','hello'}
STOP = set('sono come cosa quale quali quando dove quanto quanti quella questo questa della dello delle '
           'alberto nova perché dimmi ancora allora vorrei puoi potresti nella alla hanno'.split())


def words(text):
    return set(re.findall(r"[^\W_]{4,}", text.casefold())) - STOP


def recall(store, text, history, check):
    """Return compact reply context and local rows for duplicate/conflict detection."""
    clean = text.casefold().strip(' .,!?')
    if clean in SMALL:
        return {}, []
    count = COUNT.search(text)
    if count:
        kind = 'preference' if count[1].casefold() in ('preferenze', 'gusti') else 'any'
        return {'count': store.count(kind), 'type': kind}, []
    previous = next((m['content'] for m in reversed(history) if m['role']=='user'), '')
    follow = bool(previous and FOLLOW.match(clean) and len(clean.split()) <= 12)
    queries = [text]
    if follow:
        queries.append(previous[-300:] + ' ' + text)
    ranked = {}
    combined = ' '.join(queries)
    personal = bool(PERSONAL.search(combined))
    implicit = any(QUESTION.search(q) and not IMPERSONAL.search(q)
                   and re.search(r'\b[^\W_]{3,}o\b', q, re.I) for q in queries)
    personal = personal or implicit
    for query in queries:
        check()
        terms = words(query)
        for row in store.search(query):
            score = row['score']
            overlap = len(terms & words(row['text']))
            rank = score + .018 * min(overlap, 2)
            if row['id'] not in ranked or rank > ranked[row['id']][0]:
                ranked[row['id']] = (rank, row, overlap)
    rows = sorted(ranked.values(), key=lambda entry: entry[0], reverse=True)
    # Keep one more alternative only when the leading result is weak and ambiguous.
    limit = 3 if personal and rows and rows[0][0] < .80 else 2
    matches = []
    for index, (rank, row, overlap) in enumerate(rows):
        if len(matches) == limit or rank < rows[0][0] - .032:
            break
        gap = rank - rows[index+1][0] if index+1 < len(rows) else 0
        if not (overlap or personal or ('?' in text and rank >= .84 and gap >= .03)):
            continue
        if row['score'] < .76 and not overlap:
            continue
        # Preserve entire facts. A truncated negation can reverse the meaning.
        item = {'text': row['text']}
        if row.get('valid_until'):
            item['valid_until'] = row['valid_until']
        if len(json.dumps(matches+[item], ensure_ascii=False).encode()) <= 600:
            matches.append(item)
    diagnostic(f'Memoria: ricerca locale, risultati={len(rows)}, inviati={len(matches)}, seguito={follow}')
    known = []
    for rank, row, overlap in rows[:3]:
        if (overlap or (rank >= .79 and rank >= rows[0][0] - .035)) and (
                sum(len(r['text']) for r in known) + len(row['text']) <= 600):
            known.append(row)
    return ({'candidate_memories': matches} if matches else {}), known
