"""One spoken edit or deletion at a time. Only explicit commands can confirm."""
from dataclasses import dataclass
import re
from time import monotonic

from nova_core.speech.speech_text import normalize_speech_numbers

PREFIX = (r"^(?:nova[,.: ]+)?(?:per favore[, ]+)?"
          r"(?:(?:ti chiedo di|puoi|potresti|vorrei(?: che tu)?|voglio(?: che tu)?|mi piacerebbe|senti|per cortesia|"
          r"mi puoi|mi potresti|adesso|ora|allora|ok|va bene|per favore|nova|ti ho chiesto di|ti ho detto di)[,.: ]+)*")
COMMAND = re.compile(
    PREFIX + r"(elimina(?:re|mi|ssi)?|elimini|cancella(?:re|mi|ssi)?|cancelli|dimentica(?:re)?|rimuovi|rimuovere|"
    r"modifica(?:re)?|modificassi|modifichi|aggiorna(?:re)?|correggi|correggere|"
    r"cambia(?:re)?|sostituisci|sostituire)\s+"
    r"(?:(?:dalla (?:tua )?memoria|dai (?:tuoi )?ricordi)\s+(?=(?:il|un|quel)\s))?"
    r"(?:(?:il|un|la|quel|quella|questo|quell[’'])\s*)?(?:mi[oa]\s+)?"
    r"(?:ricordo|memoria|preferenza|informazione|dalla memoria|dai miei ricordi|dai tuoi ricordi|(?=che\s))\b[\s,:-]*(.*)$", re.I)
LIST = re.compile(PREFIX + r"(?:estrai(?:mi)?|estrarre|estraessi|elenca(?:mi|re|ssi)?|mostra(?:mi|re|ssi)?|"
                  r"leggi(?:mi)?|leggere|dimmi|vedere|visualizza(?:re)?|quali sono)\s+"
                  r"(?:tutti\s+)?(?:i\s+)?(?:(?:miei|tuoi)\s+)?ricordi"
                  r"(?:\s+(?:salvati|memorizzati|su di me|che hai|in memoria|a disposizione|personali))*$", re.I)
MORE = {'continua con gli altri ricordi', 'mostrami gli altri ricordi', 'pagina successiva'}
RESUME = 'riprendi la gestione dei miei ricordi personali'
CANCEL = {'annulla', 'annulla la modifica', 'annulla la cancellazione', 'lascia perdere', 'no', 'no grazie'}
AGE = re.compile(r"\betà\b|\beta\b|\b\d{1,3} anni\b|\banni (?:ho|ha)\b", re.I)
NEW_TEXT = re.compile(r"(?:il nuovo ricordo (?:è|e')|il nuovo testo (?:è|e')|"
                      r"sostituiscilo con|deve diventare|scrivi invece|ora invece)\s*[:,]?\s+", re.I)
CONFIRM = {'delete': 'confermo la cancellazione di questo ricordo',
           'edit': 'confermo la modifica di questo ricordo'}
NEXT = 'mostrami il ricordo successivo'
TTL = 120


def clean(text):
    return ' '.join(text.strip(' .!?').split())


def command(text):
    spoken = clean(text)
    match = COMMAND.fullmatch(spoken)
    if not match and ages(spoken):
        # Resolve an age-specific reference locally, still requiring a preview.
        expanded = re.sub(r"\b(quello|quel ricordo)\s+(?=su|di|relativo|riguardante)",
                          "il ricordo ", spoken, count=1, flags=re.I)
        match = COMMAND.fullmatch(expanded)
    if match and match[2].casefold().startswith('che ') and not match[1].casefold().startswith(
            ('dimentica', 'elimina', 'cancella', 'rimuov')):
        # Keep bare 'correggi che ...' out of the memory path.
        if not re.search(r'\b(ricordo|preferenza|informazione|memoria)\b', text, re.I):
            return None
    return match


def answer_text(text):
    return re.sub(r'^nova[, ]+', '', clean(text), flags=re.I)


def confirmation_action(text):
    """Recognize only complete, explicit assent. Never use substring or fuzzy matching."""
    if '?' in text:
        return None
    words = re.sub(r"[,.:;!\s]+", " ", text.casefold().replace("’", "'")).strip()
    words = re.sub(r"^(?:(?:sì|si|nova|ok|va bene) ){1,2}", "", words)
    words = re.sub(r" (?:per favore|grazie|nova)$", "", words)
    if re.fullmatch(r"(?:io )?confermo di (?:voler )?(?:eliminare|cancellare) (?:questo|il) ricordo", words):
        return 'delete'
    if re.fullmatch(r"(?:io )?confermo (?:la cancellazione|l' ?eliminazione|la rimozione)"
                    r"(?: (?:di questo|di quel|del) ricordo)?", words):
        return 'delete'
    if re.fullmatch(r"(?:io )?confermo (?:la modifica|l' ?aggiornamento)"
                    r"(?: (?:di questo|di quel|del) ricordo)?", words):
        return 'edit'
    return None


def confirmation(text):
    return confirmation_action(text) is not None


def cancellation(text):
    words = re.sub(r"[,.:;!\s]+", " ", answer_text(text).casefold()).strip()
    return words in CANCEL or bool(re.match(r"^(?:no|non|annulla|ferma|lascia perdere)\b", words))


# Map spoken Italian ages as well as numerals, without matching 32 inside 132.
_AGES = {normalize_speech_numbers(str(i), 'it').replace('é','e'): i for i in range(1,126)}
_YEAR_VALUE = re.compile(r"\b(\d+|[a-zé]+)\s+anni\b", re.I)


def ages(text):
    words = text.casefold().replace('é','e')
    words = re.sub(r"\b(venti|trenta|quaranta|cinquanta|sessanta|settanta|ottanta|novanta) "
                   r"(due|tre|quattro|cinque|sei|sette|nove) anni\b", r"\1\2 anni", words)
    return {int(token) if token.isdigit() else _AGES[token]
            for token in _YEAR_VALUE.findall(words) if token.isdigit() or token in _AGES}



def is_request(text):
    return bool(command(text) or LIST.fullmatch(clean(text)) or confirmation(text)
                or NEW_TEXT.match(answer_text(text))
                or answer_text(text).casefold() in MORE | {NEXT, RESUME})


def age_replacement(old, spoken):
    if not AGE.search(old):
        return None
    match = re.fullmatch(r"(?:(?:io )?(?:ho|ne ho|sono|la mia età è(?: di)?) )?"
                         r"(\d{1,3})(?: anni)?", clean(spoken), re.I)
    if match and 1 <= int(match[1]) <= 125:
        return {'text': f'Alberto ha {int(match[1])} anni.', 'type':'fact', 'domain':'personal'}
    return None


@dataclass
class Proposal:
    action: str
    matches: list
    expires: float
    replacement: dict | None = None
    source: str = ''

    @property
    def target(self):
        return self.matches[0]

    def prompt(self):
        old = self.target['text']
        if self.action == 'delete':
            question = f'Vuoi eliminare questo ricordo? «{old}»'
        elif self.replacement:
            question = f'Vuoi sostituire «{old}» con «{self.replacement["text"]}»?'
        else:
            question = f'Ho trovato «{old}». Come vuoi correggerlo?'
        if self.action == 'delete' or self.replacement:
            question += f' Per procedere di’ “{CONFIRM[self.action].capitalize()}”.'
        if len(self.matches) > 1:
            question += f' Per un altro risultato di’ “{NEXT.capitalize()}”.'
        return question + ' Puoi anche dire “Annulla”.'


def start(match, store, listed=None):
    verb, query = match.groups()
    verb = verb.casefold()
    action = 'delete' if verb.startswith(('elimin','cancell','dimentica','rimuov')) else 'edit'
    replacement = ''
    if action == 'edit':
        parts = NEW_TEXT.split(query, maxsplit=1)
        if len(parts) == 1 and verb.startswith(('sostitui', 'modifica', 'aggiorna')):
            parts = re.split(r'\s+con\s+', query, maxsplit=1, flags=re.I)
        if len(parts) == 2:
            query, replacement = parts
    query = clean(query.strip(' ,.:'))
    query = re.sub(r"^(?:che riguarda|riguardante|relativo a|riguardo a|sulla|sul|della)\s+",
                   '', query, flags=re.I)
    if action == 'edit' and not replacement and AGE.search(query):
        # Keep the new value separate from the topic used for lookup.
        update = re.fullmatch(r"(.+?(?:età|eta))[,.: ]+(?:adesso |ora )?(?:ho |è di |è )?(\d{1,3})(?: anni)?",query,re.I)
        if update:
            query, replacement = update.groups()
    number = re.fullmatch(r'(?:numero\s+)?(\d+|uno|due|tre|quattro|cinque)',query,re.I)
    if number:
        labels = ['zero','uno','due','tre','quattro','cinque']
        key = number[1].casefold()
        pos = int(key) if key.isdigit() else labels.index(key)
        if not listed or not 1 <= pos <= len(listed):
            return None, ''
        return Proposal(action,[listed[pos-1]],monotonic()+TTL), clean(replacement)
    if len(query) < 3 or query.casefold() in {'tutto','tutti','tutte'}:
        return None, ''
    requested = ages(query)
    if requested or AGE.search(query):
        if len(requested) > 1:
            return None, ''
        matches = [row for row in store.all_active()
                   if (requested.issubset(ages(row['text'])) if requested
                       else AGE.search(row['text']) or ages(row['text']))]
        matches.sort(key=lambda row: not re.search(r'\bAlberto ha \d+ anni\b',row['text'],re.I))
        if not matches:
            return None, ''
    else:
        matches = store.search(query)
    if not matches:
        return None, ''
    return Proposal(action, matches, monotonic() + TTL), clean(replacement)


@dataclass
class PausedRequest:
    """Private, one-shot buffer. No audio, GPT history or write authorization."""
    expires: float
    proposal: Proposal | None = None
    request: str = ''
    listed: list | None = None
    page_end: int = 0
    list_until: float = 0.

    @classmethod
    def from_memory(cls, memory):
        draft = getattr(memory, 'proposal', None)
        rows = getattr(memory, 'listed', None)
        if isinstance(draft, Proposal):
            return cls(draft.expires, proposal=draft)
        if isinstance(rows, list) and rows:
            return cls(memory.list_until, listed=rows, page_end=memory.page_end,
                       list_until=memory.list_until)
        return None

    def restore(self, memory):
        memory.proposal = self.proposal
        if self.listed:
            memory.listed = self.listed
            memory.page_end = self.page_end
            memory.list_until = self.list_until
