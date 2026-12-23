"""Personal memory policy and local Qdrant storage, separate from the lesson DB."""
from nova_core.console import diagnostic, event
from nova_core.memory import memory_changes as changes
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import re
import uuid
from concurrent.futures import ThreadPoolExecutor, Future, wait
from time import time, monotonic
from nova_core.conversation.context import ROME
from nova_core.memory.memory_extraction import TYPES, DOMAINS, EXTRACTION_FORMAT, EXTRACTION_PROMPT, parse_candidates
from nova_core.memory.memory_classifier import constrain_intent
from nova_core.memory.recall import recall, SMALL

ENCODER = 'intfloat/multilingual-e5-small'
COLLECTION = 'alberto_e5_v1'
USER_ID = 'alberto'
MAX_COMMIT_WAIT = 5.0
ELICITATION = re.compile(r"\?|\b(?:mi serv(?:e|ono)|ho bisogno di|dovrei sapere|dimmi|indicami|forniscimi|"
                         r"potresti dirmi|i need|please tell me)\b", re.I)


class MemoryStore:
    def __init__(self, path):
        from qdrant_client import QdrantClient, models
        from sentence_transformers import SentenceTransformer
        self.models = models
        from nova_core.paths import model_source
        self.encoder = SentenceTransformer(model_source(ENCODER), device='cpu')
        self.client = QdrantClient(path=str(path))
        try:
            if not self.client.collection_exists(COLLECTION):
                self.client.create_collection(COLLECTION, vectors_config=models.VectorParams(
                    size=384, distance=models.Distance.COSINE))
        except Exception:
            self.client.close()
            raise

    def filters(self, kind='any', domain='any'):
        m = self.models
        fields = {'user_id': USER_ID, 'active': True, 'embedding_model': ENCODER}
        if kind in TYPES:
            fields['type'] = kind
        if domain != 'any' and domain in DOMAINS:
            fields['domain'] = domain
        return m.Filter(
            must=[m.FieldCondition(key=k, match=m.MatchValue(value=v)) for k, v in fields.items()],
            must_not=[m.FieldCondition(key='expires_ts', range=m.Range(lte=int(time())))])

    def search(self, text, kind='any', domain='any'):
        vector = self.encoder.encode('query: ' + text, normalize_embeddings=True).tolist()
        result = self.client.query_points(COLLECTION, query=vector, query_filter=self.filters(),
                                          limit=8, with_payload=True)
        def rank(point):
            return (point.score + .006 * (point.payload['type'] == kind)
                    + .006 * (domain != 'any' and point.payload['domain'] == domain))
        return [{'id': str(p.id), 'text': p.payload['text'], 'type': p.payload['type'], 'domain': p.payload['domain'],
                 'score': p.score, 'revision': p.payload.get('updated_at'), 'valid_until': p.payload.get('valid_until')}
                for p in sorted(result.points, key=rank, reverse=True)[:4]]

    def all_active(self):
        """Stable local enumeration, independent of semantic search ranking."""
        offset = None
        while True:
            rows, offset = self.client.scroll(COLLECTION, scroll_filter=self.filters(),
                offset=offset, limit=64, with_payload=True, with_vectors=False)
            for row in rows:
                yield {'id': str(row.id), 'text': row.payload['text'],
                       'revision': row.payload.get('updated_at')}
            if offset is None:
                break

    def count(self, kind='any', domain='any'):
        return self.client.count(COLLECTION, count_filter=self.filters(kind, domain), exact=True).count

    @staticmethod
    def _key(text):
        return hashlib.sha256((USER_ID + '|' + text.casefold()).encode()).hexdigest()

    def _point(self, point_id):
        rows = self.client.retrieve(COLLECTION, ids=[point_id], with_payload=True)
        return rows[0].payload if rows else None

    @staticmethod
    def _owned(payload):
        return (payload and payload.get('user_id') == USER_ID and payload.get('active') is True
                and payload.get('embedding_model') == ENCODER and payload.get('expires_ts', float('inf')) > time())

    def _resolve(self, text):
        # Older records have a deterministic ID and no text_key. Edited records
        # keep their ID, so the original text may later need a fresh UUID.
        key = self._key(text)
        legacy_id = str(uuid.UUID(key[:32]))
        existing = self._point(legacy_id)
        if self._owned(existing) and existing['text'].casefold() == text.casefold():
            return legacy_id, True
        query = self.filters()
        query.must.append(self.models.FieldCondition(key='text_key', match=self.models.MatchValue(value=key)))
        matches, _ = self.client.scroll(COLLECTION, scroll_filter=query, limit=1, with_payload=False)
        if matches:
            return str(matches[0].id), True
        return (legacy_id if existing is None else str(uuid.uuid4())), False

    def _build(self, point_id, candidate, source, vector):
        return self.models.PointStruct(id=point_id, vector=vector.tolist(), payload={
            **candidate, 'user_id': USER_ID, 'active': True, 'embedding_model': ENCODER,
            'text_key': self._key(candidate['text']), 'source': 'user_utterance',
            'source_sha256': hashlib.sha256(source.encode()).hexdigest(),
            'updated_at': datetime.now(timezone.utc).isoformat()})

    def save(self, candidates, source, check=lambda: None):
        vectors = self.encoder.encode(['passage: ' + c['text'] for c in candidates], normalize_embeddings=True)
        points = {}
        for candidate, vector in zip(candidates, vectors):
            key = self._key(candidate['text'])
            if key not in points:
                point_id, exists = self._resolve(candidate['text'])
                if exists:
                    continue
                points[key] = self._build(point_id, candidate, source, vector)
        check()
        if points:
            self.client.upsert(COLLECTION, points=list(points.values()), wait=True)
        return len(points)

    def replacement(self, proposal):
        item = proposal.replacement
        vector = self.encoder.encode('passage: ' + item['text'], normalize_embeddings=True)
        return self._build(proposal.target['id'], item, proposal.source, vector)

    def change(self, proposal, point, check):
        # Nova serializes all local writes on one worker. Recheck the exact
        # record and its revision immediately before changing it.
        target = proposal.target
        point_id = target['id']
        old = self._point(point_id)
        if (not self._owned(old) or old.get('text') != target['text']
                or old.get('updated_at') != target['revision']):
            return 'Il ricordo è cambiato o non è più disponibile. Nessuna modifica.'
        if proposal.action == 'edit':
            other, exists = self._resolve(point.payload['text'])
            if exists and other != point_id:
                return 'Il nuovo ricordo esiste già. Ho lasciato invariato quello originale.'
            check()
            self.client.upsert(COLLECTION, points=[point], wait=True)
            if self._point(point_id) != point.payload:
                raise RuntimeError('Modifica non verificata')
        elif proposal.action == 'delete':
            check()
            self.client.delete(COLLECTION, points_selector=self.models.PointIdsList(points=[point_id]), wait=True)
            if self._point(point_id) is not None:
                raise RuntimeError('Cancellazione non verificata')
        else:
            raise ValueError('Operazione sconosciuta')
        return None

    def close(self):
        self.client.close()


@dataclass
class MemoryTurn:
    context: str = ''
    reply: str | None = None
    candidates: list | None = None
    source: str = ''
    status: str = 'Nessun nuovo ricordo salvato'
    change: changes.Proposal | None = None
    point: object | None = None
    clear_history: bool = False
    job: Future | None = None
    known: tuple = ()
    generation: int = 0
    committed: bool = False
    followup: str = ''


class PersonalMemory:
    def __init__(self, store, classifier, extract, *, background=False):
        self.store, self.classifier, self.extract = store, classifier, extract
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='nova-memory') if background else None
        self._job = None
        self._generation = 0
        self.reset()
        self.last_stage = 'classificazione'

    def reset(self):
        self._generation += 1
        if self._job is not None:
            self._job.cancel()
        self.pending = None
        self.listed = []
        self.page_end = 0
        self.list_until = 0.
        self.proposal = None
        self._confirmed = None

    def _list_page(self, first, check):
        self.last_stage = 'elenco ricordi'
        check()
        if first:
            self.listed = []
            for item in self.store.all_active():
                check()
                self.listed.append(item)
            self.list_until = changes.monotonic() + changes.TTL
            self.page_end = 0
        elif not self.listed or changes.monotonic() >= self.list_until:
            return MemoryTurn(reply='Chiedimi prima di elencare tutti i ricordi.')
        total = len(self.listed)
        start = self.page_end
        if start >= total:
            return MemoryTurn(reply='Non ci sono altri ricordi.' if total else 'Non ho ricordi salvati.')
        self.page_end = min(total, start + 5)
        body = ' '.join(f"{i+1}. {self.listed[i]['text'].rstrip('.')}."
                        for i in range(start, self.page_end))
        if self.page_end < total:
            body += ' Per proseguire di’ “Continua con gli altri ricordi”.'
        return MemoryTurn(reply=f'Ricordi salvati in totale: {total}. {body}',
                          status=f'Ricordi {start+1}–{self.page_end} di {total}')

    def _manage(self, text, check):
        """Return a local response or let normal conversation continue."""
        cmd = changes.command(text)
        proposal, self.proposal = self.proposal, None
        spoken = changes.answer_text(text)
        answer = spoken.casefold()
        new_text = ''
        listing = changes.LIST.fullmatch(changes.clean(text))
        if listing or answer in changes.MORE:
            page = self._list_page(bool(listing), check)
            diagnostic('Memoria: elenco locale, ' + page.status)
            return page
        if cmd:
            self.pending = None
            self.last_stage = 'ricerca del ricordo'
            check()
            listed = self.listed[:self.page_end] if self.listed and changes.monotonic() < self.list_until else []
            proposal, new_text = changes.start(cmd, self.store, listed)
            diagnostic('Memoria: richiesta di modifica o cancellazione, candidati=' +
                       str(len(proposal.matches) if proposal else 0))
            if not proposal:
                return MemoryTurn(reply='Non ho trovato un ricordo da cambiare. Specifica un solo argomento.')
        elif proposal:
            if changes.monotonic() >= proposal.expires:
                diagnostic('Memoria: proposta scaduta.')
                return MemoryTurn(reply='La richiesta è scaduta. Non ho cambiato nulla.')
            if changes.cancellation(text):
                diagnostic('Memoria: annullamento esplicito.')
                return MemoryTurn(reply='Operazione annullata. Non ho cambiato nulla.')
            if answer == changes.NEXT:
                if len(proposal.matches) > 1:
                    proposal.matches.pop(0)
                    proposal.replacement = None
                    proposal.source = ''
                else:
                    self.proposal = proposal
                    return MemoryTurn(reply='Nessun altro risultato. ' + proposal.prompt())
            elif changes.confirmation_action(text) == proposal.action and (
                    proposal.action == 'delete' or proposal.replacement):
                diagnostic(f'Memoria: conferma esplicita ricevuta per {proposal.action}.')
                self.last_stage = 'preparazione modifica'
                check()
                point = self.store.replacement(proposal) if proposal.action == 'edit' else None
                check()
                self._confirmed = MemoryTurn(change=proposal, point=point, status='Conferma ricevuta',
                                             reply='Operazione in attesa di verifica.')
                return self._confirmed
            elif proposal.action == 'edit' and (prefix := changes.NEW_TEXT.match(spoken)):
                new_text = spoken[prefix.end():]
            elif (proposal.action == 'edit' and not proposal.replacement
                  and answer not in changes.CANCEL | {'sì','si','ok','confermo'}
                  and not changes.confirmation(text) and not text.rstrip().endswith('?')):
                new_text = spoken
            elif changes.confirmation(text):
                diagnostic('Memoria: conferma incompatibile con la proposta.')
                return MemoryTurn(reply='La conferma non corrisponde alla richiesta. Non ho cambiato nulla.')
            elif answer in {'sì', 'si', 'confermo', 'ok', 'va bene'} or re.search(
                    r"\b(conferm\w*|elimin\w*|cancell\w*|modific\w*)\b", answer):
                # The target and original deadline stay fixed. No write on unclear assent.
                self.proposal = proposal
                diagnostic('Memoria: conferma ambigua, proposta ancora in attesa.')
                return MemoryTurn(reply='Non ho riconosciuto una conferma esplicita. ' + proposal.prompt(),
                                  status='In attesa di conferma')
            else:
                diagnostic('Memoria: richiesta interrotta da una risposta diversa.')
                return MemoryTurn(reply='Ho lasciato il ricordo invariato.')
        elif changes.confirmation(text) or changes.NEW_TEXT.match(spoken) or answer == changes.NEXT:
            diagnostic('Memoria: nessuna proposta attiva.')
            return MemoryTurn(reply='Non ci sono modifiche da confermare. Per iniziare, di’ “Elimina il ricordo su…” oppure “Modifica il ricordo su…” seguito dall’argomento.')
        else:
            return None

        if new_text:
            self.last_stage = 'preparazione del nuovo ricordo'
            old = proposal.target['text']
            item = changes.age_replacement(old, new_text)
            if item is None:
                prompt = EXTRACTION_PROMPT + (
                    " Correggi il ricordo fornito usando la risposta dell'utente, anche se breve. "
                    "Restituisci solo il fatto corretto. Se la risposta non è una correzione, lista vuota.")
                items = parse_candidates(self.extract(prompt, json.dumps({
                    'message': new_text, 'previous_memory': old, 'today': datetime.now(ROME).date().isoformat()},
                    ensure_ascii=False), check), source=new_text)
                if len(items) == 1:
                    item = items[0]
            if item is None or item['text'].casefold() == old.casefold():
                proposal.replacement = None
                self.proposal = proposal
                return MemoryTurn(reply='Serve un singolo fatto personale chiaro. '
                                        'Dimmi la frase corretta oppure annulla.')
            proposal.replacement = item
            proposal.source = new_text
        diagnostic(f'Memoria: {proposal.action}, attesa=' +
                   ('correzione' if proposal.action == 'edit' and not proposal.replacement else 'conferma'))
        check()
        self.proposal = proposal
        return MemoryTurn(reply=proposal.prompt(), status='In attesa di conferma')

    def prepare(self, user_id, text, history, check=lambda: None):
        # This check precedes classifier, extractor, encoder AND storage access.
        if user_id != USER_ID:
            self.reset()
            return MemoryTurn()
        self._confirmed = None
        managed = self._manage(text, check)
        if managed is not None:
            self.pending = None
            return managed
        normalized = re.sub(r'[^\w\s]', '', text.casefold()).strip()
        if self.pending:
            pending, self.pending = self.pending, None
            if len(pending) > 2 and changes.monotonic() >= pending[2]:
                return MemoryTurn(reply='La proposta è scaduta. Non ho salvato nulla.')
            if normalized in {'confermo che puoi salvare questo ricordo', 'si', 'sì', 'si grazie', 'sì grazie', 'confermo', 'salva', 'salvali', 'va bene', 'ok', 'okay', 'daccordo', 'certo', 'certamente', 'si certo', 'sì certo', 'si ricordalo', 'sì ricordalo', 'si salvalo', 'sì salvalo', 'si va bene', 'sì va bene', 'si puoi salvarlo', 'sì puoi salvarlo', 'si memorizzalo', 'sì memorizzalo'}:
                return MemoryTurn(reply='Ho salvato i ricordi confermati.', candidates=pending[0], source=pending[1], generation=self._generation, status='Salvataggio in corso')
            if normalized in {'no', 'non salvare', 'annulla', 'no grazie'}:
                return MemoryTurn(reply='Va bene, non li salvo.', status='Salvataggio annullato')
        check()
        self.last_stage = 'ricerca locale'
        context = [{'role': item['role'], 'content': item['content'][-800:]}
                   for item in (history or [])[-2:] if item.get('role') in ('user', 'assistant')]
        started = monotonic()
        data, known = recall(self.store, text, context, check)
        diagnostic(f'Memoria: recupero locale {(monotonic()-started)*1000:.1f} ms')
        check()
        turn = MemoryTurn(source=text, known=tuple(known), generation=self._generation)
        if data:
            turn.context = json.dumps(data, ensure_ascii=False, separators=(',', ':'))
            turn.status = ('Conteggio eseguito' if 'count' in data else
                           f"Recuperati {len(data['candidate_memories'])} ricordi da valutare")
        intent = constrain_intent(text, {'write':'none'})['write']
        if 'count' in data or intent == 'blocked' or normalized in SMALL:
            return turn
        explicit = intent == 'explicit'
        generation = self._generation

        def active():
            check()
            if generation != self._generation:
                raise RuntimeError('Sessione terminata')

        def evaluate():
            # The worker only produces proposals. Storage and session state stay on the turn thread.
            active()
            if not explicit:
                answer = (context and context[-1]['role'] == 'assistant'
                          and ELICITATION.search(context[-1]['content'][-240:]) and '?' not in text)
                if not answer:
                    decision = self.classifier.classify(text, active, context=context)
                    if decision['write'] not in ('suggest', 'explicit'):
                        return []
            active()
            payload = dict(message=text, recent_context=context, today=datetime.now(ROME).date().isoformat(),
                           known=[r['text'] for r in known])
            result = self.extract(EXTRACTION_PROMPT, json.dumps(payload, ensure_ascii=False), active)
            active()
            return parse_candidates(result, source=text, known=known)

        if self._pool and not explicit:
            if self._job is not None and not self._job.done():
                turn.status = 'Analisi precedente in chiusura. Nessuna scrittura.'
                return turn
            turn.job = self._job = self._pool.submit(evaluate)
        else:
            self.last_stage = 'estrazione'
            self._stage(turn, evaluate(), explicit)
        return turn

    def _stage(self, turn, candidates, explicit):
        diagnostic(f'Memoria: candidati validati={len(candidates)}, esplicito={explicit}')
        if not candidates:
            if explicit:
                turn.reply = 'Non ho trovato nuovi fatti personali da salvare.'
            return
        conflicts = [item for item in candidates if 'conflict' in item]
        if conflicts:
            # One conflict at a time. Never silently commit a partial batch.
            item = conflicts[0]
            target = turn.known[item.pop('conflict')-1]
            self.proposal = changes.Proposal('edit', [target], changes.monotonic()+changes.TTL, item, turn.source)
            turn.reply = self.proposal.prompt()
            if len(candidates) > 1:
                turn.reply += ' Gli altri dati di questa frase non sono stati salvati.'
            turn.status = 'Conflitto. In attesa di conferma'
        elif not explicit and any(c['type']=='event' or 'valid_until' in c for c in candidates):
            self.pending = (candidates, turn.source, changes.monotonic() + changes.TTL)
            turn.status = 'In attesa di conferma'
            turn.reply = 'Vuoi che ricordi questo? ' + '. '.join(c['text'] for c in candidates)
        else:
            turn.candidates = candidates
            turn.status = 'Salvataggio in corso'
            if explicit:
                turn.reply = 'Ho memorizzato: ' + '; '.join(c['text'] for c in candidates)

    def _finish_job(self, turn, check):
        # Bound how long an optional write can delay the next microphone turn.
        deadline = monotonic() + MAX_COMMIT_WAIT
        while not turn.job.done():
            check()
            if monotonic() >= deadline:
                self._generation += 1
                turn.job.cancel()
                turn.status = 'Tempo scaduto. Nessun nuovo ricordo salvato.'
                return
            wait([turn.job], timeout=.05)
        check()
        if turn.generation == self._generation:
            self._stage(turn, turn.job.result(), False)
            turn.followup, turn.reply = turn.reply or '', None

    def commit(self, user_id, turn, check=lambda: None):
        if user_id != USER_ID:
            self.reset()
            return
        if turn.committed or (turn.generation and turn.generation != self._generation):
            return
        if turn.job is not None:
            try:
                self._finish_job(turn, check)
            finally:
                turn.job = None
            if turn.generation != self._generation:
                return
        if turn.change is not None:
            if turn is not self._confirmed:
                turn.status = turn.reply = 'Conferma non più valida. Nessuna modifica.'
                return
            self._confirmed = None
            proposal, turn.change = turn.change, None
            self.last_stage = 'aggiornamento archivio'
            if (changes.monotonic() >= proposal.expires or
                    (proposal.replacement or {}).get('expires_ts', float('inf')) <= time()):
                turn.status = turn.reply = 'Richiesta scaduta. Nessuna modifica.'
                return
            try:
                error = self.store.change(proposal, turn.point, check)
            except Exception:
                check()
                turn.clear_history = True
                turn.status = turn.reply = 'Non ho potuto verificare il risultato. Controlla il ricordo prima di riprovare.'
                return
            turn.clear_history = error is None
            diagnostic(f"Memoria: {proposal.action}, operazione verificata={error is None}")
            turn.status = turn.reply = error or ('Ho eliminato il ricordo.' if proposal.action == 'delete'
                                                else 'Ho aggiornato il ricordo.')
            return
        if turn.candidates:
            self.last_stage = 'salvataggio'
            check()
            if any(c.get('expires_ts', float('inf')) <= time() for c in turn.candidates):
                turn.status = turn.reply = 'La proposta è scaduta. Nessun salvataggio.'
                return
            count = self.store.save(turn.candidates, turn.source, check)
            turn.committed = True
            turn.status = (f'Salvati {count} ricordi su disco' if count else 'Ricordo già presente')
            event('Memoria: ' + turn.status, flush=True)

    def close(self):
        self.reset()
        if self._pool:
            self._pool.shutdown(wait=False, cancel_futures=True)
        self.store.close()
