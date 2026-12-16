"""Count visible jargon without exporting transcript text or identities."""
import argparse
import collections
import datetime as dt
import hashlib
import json
import math
import os
from pathlib import Path
import random
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
VAULT = ROOT / '.compass'
WORDS = re.compile(r"\b\w+(?:['-]\w+)*\b", re.UNICODE)
IDS = re.compile(r'\b(TASK-\d{3,}|[DO]-\d{2,}|(?:PLAN|SPEC|ADR)-\d{3,})\b')
MEANING = re.compile(
    r"\b(?:what (?:does|do|is|are)\b[^?\n]{0,100}\bmean|"
    r"what (?:do you|did you) mean|what(?:'s| is) (?:a|an|the|this|that)\b|"
    r"what are (?:these|those)\b|what (?:does|is)\b[^?\n]{0,80}\bstand for|"
    r"(?:explain|clarify|define)\b|i (?:don.?t|do not) understand|"
    r"o que (?:isso |isto )?(?:significa|quer dizer)|"
    r"o que (?:e|é|são)\b|(?:explique|explica|esclareça)\b|"
    r"n[aã]o entendi)\b", re.I)
AUDIT_FINGERPRINT = '4910c1d07c23ecff8b3e0d22684a4e9f2df43354b257066eb98ce19a387fbf08'
AUDIT_FALSE = {4: 'executable_path', 11: 'directory_listing', 15: 'ordinary_verb', 27: 'ordinary_verb'}


def timestamp(value):
    try:
        result = dt.datetime.fromisoformat(value.replace('Z', '+00:00'))
        return result if result.tzinfo else result.replace(tzinfo=dt.timezone.utc)
    except (ValueError, TypeError, AttributeError):
        return None


def visible(text, document=False):
    if document:
        text = re.sub(r'\A\ufeff?---\s*\n.*?\n---\s*(?:\n|$)', '', text, count=1, flags=re.S)
    text = re.sub(r'<!--.*?-->', '', text, flags=re.S)
    text = re.sub(r'!?\[\[([^\]\n]+)\]\]',
                  lambda m: m[1].split('|', 1)[1] if '|' in m[1] else m[1].rsplit('/', 1)[-1], text)
    text = re.sub(r'!?\[([^\]\n]*)\]\([^\n)]*(?:\([^\n)]*\)[^\n)]*)*\)', r'\1', text)
    text = re.sub(r'^\s*\[[^\]\n]+\]:\s+\S+.*$', '', text, flags=re.M)
    return text


def normalized(text):
    return ' '.join(WORDS.findall(text.casefold().replace('-', ' ')))


def titles():
    result = collections.defaultdict(set)
    for path in sorted(VAULT.rglob('*.md')):
        if any(part in {'tmp', '.obsidian'} for part in path.relative_to(VAULT).parts):
            continue
        ids = re.findall(r'(?:PLAN|SPEC|ADR)-\d{3,}', path.name)
        if not ids:
            continue
        try:
            text = path.read_text(encoding='utf-8-sig')
        except OSError:
            continue
        names = re.findall(r'^title:\s*[\'"]?(.*?)[\'"]?\s*$', text[:4000], re.M)
        names += re.findall(r'^#\s+(.+)$', text, re.M)[:1]
        names.append(re.sub(r'^(?:PLAN|SPEC|ADR)-\d{3,}-?', '', path.stem))
        for ident in ids:
            for name in names:
                name = re.sub(r'\b(?:PLAN|SPEC|ADR)-\d{3,}\b', '', name)
                if WORDS.findall(name):
                    result[ident].add(normalized(name))
    return result


def vocabulary():
    text = (ROOT / 'plugin/skills/obsidian/documents.md').read_text(encoding='utf-8-sig')
    rows = []
    for line in text.split('### Plain words', 1)[1].splitlines():
        if not line.startswith('| ') or line.startswith('| Coined term'):
            continue
        left, right = [x.strip().replace('`', '').replace('"', '') for x in line.split('|')[1:3]]
        terms = [x.strip() for x in left.split(',')]
        if left == 'warm, cold, hot tier':
            terms = ['warm tier', 'cold tier', 'hot tier']
        if left.startswith('complexity:'):
            terms = ['complexity:']
        for term in terms:
            term = re.sub(r'\s*\[\.\.\.\]', '', term)
            expression = re.escape(term).replace(r'\ ', r'\s+')
            if term == 'complexity:':
                expression += r'\s*[SML]\b'
            elif term in {'Wave 1', 'Wave 2'}:
                expression = r'Wave\s+\d+'
                term = 'wave N'
            elif term == 'PASS':
                expression = r'(?-i:PASS)'
            elif term in {'hook', 'gate', 'facet', 'domain', 'unit', 'wikilink', 'overlay', 'ledger'}:
                expression += 's?'
            expression = r'(?<!\w)' + expression + (r'(?!\w)' if term[-1].isalnum() else '')
            glosses = [normalized(g) for g in re.split(r',|;', right) if len(WORDS.findall(g)) >= 2]
            if right in {'properties', 'link', 'touches:'}:
                glosses.append(normalized(right))
            if term == 'uncovered':
                glosses.append('missing')
            rows.append((term.casefold(), expression, glosses))
    unique = {expression: (term, expression, glosses) for term, expression, glosses in rows}
    return sorted(unique.values(), key=lambda x: len(x[0]), reverse=True)


class Detector:
    def __init__(self, title_map=None):
        self.titles = titles() if title_map is None else title_map
        self.rows = vocabulary()
        self.pattern = re.compile('|'.join('(?P<t%d>%s)' % (i, row[1]) for i, row in enumerate(self.rows)), re.I)

    def flags(self, text):
        result = []
        for match in IDS.finditer(text):
            value = match[0]
            if value.startswith('TASK-'):
                kind = 'task_id'
            elif value.startswith(('D-', 'O-')):
                kind = 'decision_id' if value.startswith('D-') else 'outcome_id'
            else:
                prefix = normalized(text[max(0, match.start()-300):match.start()])
                known = self.titles.get(value, set())
                if any((' '+prefix).endswith(' '+title) for title in known):
                    continue
                if value.startswith('ADR-') and prefix.endswith('decision record'):
                    continue
                kind = 'untitled_document_id'
            result.append((match.start(), match.end(), kind, kind))
        for match in self.pattern.finditer(text):
            term, _, glosses = self.rows[int(match.lastgroup[1:])]
            line_start = text.rfind('\n\n', 0, match.start()) + 2
            if line_start == 1:
                line_start = 0
            line_end = text.find('\n\n', match.end())
            if line_end < 0:
                line_end = len(text)
            around = normalized(text[max(line_start, match.start()-80):min(line_end, match.end()+100)])
            if term == 'wave n':
                number = re.search(r'\d+', match[0])[0]
                glosses = ['stage '+number]
            elif term == 'complexity:':
                size = {'s': 'small', 'm': 'medium', 'l': 'large'}[match[0][-1].lower()]
                glosses = ['size '+size]
            if any(re.search(r'(?<!\w)' + re.escape(g) + r'(?!\w)', around) for g in glosses):
                continue
            result.append((match.start(), match.end(), 'coined_term', term))
        return sorted(result)


def transcript_files():
    bases = [Path.home() / '.claude/projects']
    profiles = Path(os.environ.get('SystemDrive', 'C:') + '/Users')
    if profiles.is_dir():
        bases += [p / '.claude/projects' for p in profiles.iterdir() if p.is_dir()]
    groups = []
    for base in dict.fromkeys(bases):
        try:
            files = sorted(base.glob('*compass*/*.jsonl'))
        except OSError:
            continue
        if files:
            groups.append(files)
    if len(groups) != 1:
        raise ValueError('transcript_root_count_' + str(len(groups)))
    return groups[0]


def text_content(obj):
    content = obj.get('message', {}).get('content', [])
    if isinstance(content, str):
        return content
    return '\n'.join(b.get('text', '') for b in content if isinstance(b, dict) and b.get('type') == 'text') if isinstance(content, list) else ''


def human_text(obj):
    if obj.get('type') != 'user' or obj.get('isMeta') or obj.get('isCompactSummary') or obj.get('isSidechain') or 'toolUseResult' in obj:
        return ''
    origin = obj.get('origin')
    if isinstance(origin, dict) and origin.get('kind') not in {'human', 'user'}:
        return ''
    text = text_content(obj)
    if re.match(r'\s*<(?:task-notification|teammate-message|local-command-stdout|system-reminder)', text):
        return ''
    return text


def chat_documents(start, end, stats):
    documents = []
    seen = set()
    files = transcript_files()
    stats['files_discovered'] = len(files)
    for path in files:
        events = []
        with path.open(encoding='utf-8-sig') as stream:
            for line in stream:
                try:
                    obj = json.loads(line)
                except ValueError:
                    stats['malformed_records'] += 1
                    continue
                if isinstance(obj, dict):
                    events.append(obj)
        next_human = None
        file_count = 0
        for obj in reversed(events):
            when = timestamp(obj.get('timestamp'))
            human = human_text(obj)
            if human:
                next_human = (obj.get('uuid') or hashlib.sha256(human.encode()).hexdigest(), human, when)
            if obj.get('type') != 'assistant' or obj.get('isSidechain') or when is None or not start <= when <= end:
                continue
            if not isinstance(obj.get('message', {}).get('content'), list):
                stats['nonblock_assistant_records'] += 1
                continue
            raw = text_content(obj)
            if not raw.strip():
                continue
            key = (obj.get('uuid'), hashlib.sha256(raw.encode()).digest())
            if key in seen:
                stats['duplicate_assistant_records'] += 1
                continue
            seen.add(key)
            text = visible(raw)
            following = next_human if next_human and next_human[2] and next_human[2] <= end else None
            documents.append({'surface': 'chat', 'text': text, 'reply': following})
            file_count += 1
        stats['files_with_eligible_text'] += bool(file_count)
    return documents


def review_target(name, surface):
    base = ROOT if surface in {'vscode', 'cursor'} else VAULT
    target = (base / name).resolve()
    return target if target.is_relative_to(VAULT.resolve()) else None


def review_documents(stats, historical=False):
    documents = []
    seen = set()
    for path in sorted((VAULT / 'tmp/review').glob('*.json')):
        stats['json_files'] += 1
        try:
            obj = json.loads(path.read_text(encoding='utf-8-sig'))
        except (OSError, ValueError):
            stats['malformed_json'] += 1
            continue
        if not isinstance(obj, dict) or 'return' not in obj or 'verdict' in obj or not isinstance(obj.get('file'), str):
            continue
        stats['requests'] += 1
        entries = obj.get('files') or [{'file': obj['file']}]
        names = list(dict.fromkeys([obj['file']] + [e['file'] for e in entries if isinstance(e, dict) and isinstance(e.get('file'), str)]))
        for name in names:
            stats['requested_references'] += 1
            target = review_target(name, obj.get('surface'))
            if target is None:
                stats['outside_vault'] += 1
                continue
            commit = obj.get('commit')
            key = (str(target), commit) if historical else str(target)
            if key in seen:
                stats['duplicate_references'] += 1
                continue
            seen.add(key)
            raw = None
            if historical and isinstance(commit, str) and re.fullmatch(r'[0-9a-f]{40}', commit):
                result = subprocess.run(
                    ['git', '-c', 'safe.directory='+ROOT.as_posix(), 'show',
                     commit+':'+target.relative_to(ROOT).as_posix()], cwd=ROOT, capture_output=True,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
                if result.returncode == 0:
                    raw = result.stdout.decode('utf-8-sig', errors='replace')
                    stats['commit_versions_read'] += 1
                else:
                    stats['commit_versions_unavailable'] += 1
            if raw is None and not historical:
                try:
                    raw = target.read_text(encoding='utf-8-sig')
                except OSError:
                    pass
            if raw is None:
                stats['unavailable_documents'] += 1
                continue
            documents.append({'surface': 'review_history' if historical else 'review', 'text': visible(raw, document=True), 'reply': None})
    return documents


def measure(documents, detector):
    kinds = collections.Counter()
    terms = collections.Counter()
    words = 0
    flagged_documents = 0
    next_turns = {}
    for doc in documents:
        doc['flags'] = detector.flags(doc['text'])
        words += len(WORDS.findall(doc['text']))
        flagged_documents += bool(doc['flags'])
        for _, _, kind, term in doc['flags']:
            kinds[kind] += 1
            if kind == 'coined_term':
                terms[term] += 1
        if doc['reply']:
            key, reply, _ = doc['reply']
            row = next_turns.setdefault(key, {'flagged': False, 'meaning': bool(MEANING.search(reply)),
                                            'explicit_meaning': bool(re.search(r'\b(?:mean|meaning|significa|quer dizer)\b', reply, re.I))})
            row['flagged'] |= bool(doc['flags'])
    flags = sum(kinds.values())
    return {'texts': len(documents), 'words': words, 'flags': flags, 'flags_per_1000_words': round(1000*flags/words, 3) if words else None,
            'texts_with_flags': flagged_documents, 'kinds': kinds, 'top_terms': terms.most_common(12),
            'texts_with_following_human_turn': sum(bool(doc['reply']) for doc in documents),
            'flagged_texts_with_following_human_turn': sum(bool(doc['flags']) and bool(doc['reply']) for doc in documents),
            'following_human_turns': len(next_turns), 'following_turns_after_flags': sum(r['flagged'] for r in next_turns.values()),
            'meaning_candidates_after_flags': sum(r['flagged'] and r['meaning'] for r in next_turns.values()),
            'explicit_meaning_candidates_after_flags': sum(r['flagged'] and r['meaning'] and r['explicit_meaning'] for r in next_turns.values()),
            'meaning_candidates_without_flags': sum(not r['flagged'] and r['meaning'] for r in next_turns.values())}


def features(doc, flag):
    start, end, kind, term = flag
    text = doc['text']
    line_start = text.rfind('\n', 0, start)+1
    line_end = text.find('\n', end)
    if line_end < 0:
        line_end = len(text)
    line = text[line_start:line_end]
    context = text[max(0, start-180):min(len(text), end+180)].casefold()
    before = text[:start]
    fence = len(re.findall(r'^\s*(?:```|~~~)', before, re.M)) % 2 == 1
    span = text[line_start:start].count('`') % 2 == 1
    token_start = max(text.rfind(' ', line_start, start), line_start-1)+1
    token_end = text.find(' ', end, line_end)
    token = text[token_start:token_end if token_end >= 0 else line_end]
    categories = {
        'testing': r'\b(?:tests?|pytest|assert|unittest|failures?|passed|passing|checks?)\b',
        'shell': r'\b(?:python|git|npm|command|cli|invoke|run|script|powershell)\b',
        'definition': r'\b(?:means?|meaning|defined?|definition|called|gloss|explained?|jargon|plain words)\b',
        'document_structure': r'\b(?:heading|properties|field|schema|parser|parse|yaml|markdown|table|code)\b',
        'workflow': r'\b(?:approved?|approval|plan|spec|task|stage|review|build|research|decision)\b',
        'classification': r'\b(?:folder|topic|tag|taxonomy|classify|filing|workstream)\b',
        'installation': r'\b(?:install|installed|materialize|materialization|platform|runtime|adapter|tool)\b',
        'network': r'\b(?:server|network|localhost|https?|port|hostname|remote)\b',
        'term_measurement': r'\b(?:detector|leaks?|flags?|false positive|coined term)\b',
    }
    return {'surface': doc['surface'], 'kind': kind, 'term': term, 'fence': fence, 'inline_code': span,
            'path_token': bool(re.search(r'[/\\]|\.md\b|\.py\b', token)), 'heading': bool(re.match(r'\s*#+ ', line)),
            'table': line.lstrip().startswith('|'), 'line_words': len(WORDS.findall(line)),
            'context_categories': {k: len(re.findall(pattern, context)) for k, pattern in categories.items() if re.search(pattern, context)},
            'definition_punctuation': bool(re.search(r'\b'+re.escape(text[start:end])+r'\s*\(', line, re.I)),
            'colon_after': text[end:end+2].lstrip().startswith(':')}


def self_test():
    d = Detector({'SPEC-123': {'human readable title'}, 'SPEC-124': {'example'}})
    cases = [
        ('TASK-123 D-01 O-02 SPEC-123', 4),
        ('Human Readable Title (SPEC-123)', 0),
        ('Different Title (SPEC-123)', 1),
        ('decision record (ADR-123)', 0),
        ('gatekeeping hostnames passphrase', 0),
        ('frontmatter (properties)', 0),
        ('frontmatter\n(properties)', 0),
        ('uncovered (missing)', 0),
        ('Example (SPEC-124)', 0),
        ('Counterexample (SPEC-124)', 1),
        ('unit folder', 1),
        ('Wave 7', 1),
        ('Wave 7 (Stage 7)', 0),
        ('Tests pass after the second pass.', 0),
        ('PASS', 1),
        ('complexity: M', 1),
        ('complexity: M (size: medium)', 0),
        ('D-01 D-01', 2),
        (visible('[[SPEC-123-title|Human Readable Title (SPEC-123)]]'), 0),
        (visible('[a title](SPEC-123-file.md)'), 0),
        (visible('---\ndepends_on: SPEC-123\n---\nClear text', True), 0),
    ]
    for text, expected in cases:
        assert len(d.flags(text)) == expected, 'synthetic detection mismatch'
    assert not human_text({'type':'user','toolUseResult':{},'message':{'content':'what does this mean?'}})
    assert not human_text({'type':'user','origin':{'kind':'task-notification'},'message':{'content':'what does this mean?'}})
    assert MEANING.search('What does this mean?') and MEANING.search('O que isso significa?')
    assert not MEANING.search('Please continue.')
    expected = (VAULT / 'docs/example.md').resolve()
    assert review_target('docs/example.md', 'obsidian') == expected
    assert review_target('.compass/docs/example.md', 'vscode') == expected
    assert review_target('../outside.md', 'obsidian') is None
    print(json.dumps({'self_tests_passed': len(cases)+7}))


def audit(documents, sample):
    """Report manual binary grades for the matching anonymized sample."""
    digest = hashlib.sha256()
    for doc in documents:
        digest.update(json.dumps([doc['surface'], doc['text'], doc['flags']], ensure_ascii=True).encode())
        digest.update(b'\n')
    if digest.hexdigest() != AUDIT_FINGERPRINT:
        return {'status': 'corpus_changed_requires_new_grading'}
    counts = collections.Counter()
    for index, (doc, _) in enumerate(sample, 1):
        counts[doc['surface']+('_false' if index in AUDIT_FALSE else '_true')] += 1
    n, false = len(sample), len(AUDIT_FALSE)
    p, z = false/n, 1.96
    center = (p+z*z/(2*n))/(1+z*z/n)
    half = z*math.sqrt(p*(1-p)/n+z*z/(4*n*n))/(1+z*z/n)
    return {'status': 'graded', 'sample_size': n, 'true_leaks': n-false, 'false_positives': false,
            'false_positive_fraction_percent': round(p*100, 1), 'by_surface': counts,
            'false_positive_reasons': collections.Counter(AUDIT_FALSE.values()),
            'wilson_95_percent': [round((center-half)*100, 1), round((center+half)*100, 1)],
            'grading_basis': 'manual_privacy_filtered_structural_evidence', 'confidence': 'low'}


SURFACES = ('chat', 'questions', 'reports', 'review', 'rendered', 'commands')
COVERAGE = ('explained_identifiers', 'ordinary_words', 'command_code', 'titles',
            'diagrams', 'embedded_text', 'unexplained_terms')
PRIVATE_ROOT = Path.home() / '.compass' / 'translation'
RUBRIC = (
    'A leak is a visible identifier or house term without its plain explanation in the '
    'displayed context. Read the entire text and context. Enumerate every leak, including '
    'terms outside any dictionary. Use zero-based Python character offsets into text, '
    'with an exclusive end, for the smallest complete identifier or term. Also annotate '
    'explained identifiers and ordinary word uses as clear. Examine command/code spans, '
    'titles, diagrams and embedded text explicitly; their syntax alone is not an explanation. '
    'Executable syntax can be clear when its meaning is sufficient in context. Hidden '
    'destinations and properties are not visible leaks, but text shown in an expanded or '
    'rendered view is visible. Excluding text from a counter does not translate it. '
    'Mark uncertainty ambiguous and leave it for the human. Record a reason for each span. '
    'For each coverage category record reviewed or absent. Set complete only after checking '
    'the whole unit for both leaks and non-leak uses. Grade text; context supplies explanations '
    'and is not counted a second time.'
)
BRIEF = (
    'Grade independently using only this packet and this brief. Do not implement or inspect '
    'the detector, other reviewer grades, source manifests, sample metadata, provisional '
    'grades, project hot-path files, or inherited conversation. Use a fresh agent with no '
    'history and a scratch location outside the project. Record your agent identity and '
    'every loaded context source. Only brief and packet are permitted. A human must inspect '
    'the actual launch brief and loaded context before confirming separation.'
)
METRICS = ('units', 'words', 'baseline_words', 'capture_words', 'candidate_flags', 'correct_flags',
           'false_alarms', 'missed_leaks', 'leaks', 'affected_units')


class AuditError(ValueError):
    """A validation error whose code contains no source text or source location."""


def require(condition, code):
    if not condition:
        raise AuditError(code)


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=True,
                                     separators=(',', ':')).encode()).hexdigest()


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, 'duplicate_json_key')
        result[key] = value
    return result


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'), object_pairs_hook=_unique_object)


def load_corpus(manifest_path):
    """Load explicit text captures and preserve their byte hashes and complete context."""
    manifest_path = Path(manifest_path).expanduser().resolve()
    raw_manifest = manifest_path.read_bytes()
    manifest = json.loads(raw_manifest.decode('utf-8-sig'), object_pairs_hook=_unique_object)
    require(isinstance(manifest, dict) and isinstance(manifest.get('sources'), list),
            'invalid_source_manifest')
    result = {'manifest_path': str(manifest_path),
              'manifest_sha256': hashlib.sha256(raw_manifest).hexdigest(),
              'sources': [], 'units': []}
    seen = set()
    for index, entry in enumerate(manifest['sources']):
        require(isinstance(entry, dict), 'invalid_source')
        surface, fmt = entry.get('surface'), entry.get('format', 'text')
        synthetic = entry.get('synthetic', False)
        require(surface in SURFACES and fmt in {'text', 'jsonl'} and type(synthetic) is bool,
                'invalid_source')
        require(isinstance(entry.get('path'), str) and entry['path'].strip(), 'invalid_source_path')
        path = (manifest_path.parent / Path(entry['path']).expanduser()).resolve()
        require(path not in seen and path != manifest_path, 'duplicate_source')
        seen.add(path)
        source = {'path': str(path), 'surface': surface, 'format': fmt, 'synthetic': synthetic}
        try:
            data = path.read_bytes()
        except OSError:
            source['status'] = 'unavailable'
            result['sources'].append(source)
            continue
        source.update(status='available', sha256=hashlib.sha256(data).hexdigest())
        result['sources'].append(source)
        raw = data.decode('utf-8-sig')
        records = ([{'text': raw, 'context': raw}] if fmt == 'text' else
                   [json.loads(line, object_pairs_hook=_unique_object)
                    for line in raw.splitlines() if line.strip()])
        for record_index, record in enumerate(records):
            require(isinstance(record, dict) and isinstance(record.get('text'), str)
                    and record['text'].strip(), 'invalid_text_unit')
            text = record['text']
            context = record.get('context', text)
            require(isinstance(context, str) and text in context, 'incomplete_context')
            result['units'].append({
                'unit_id': fingerprint([str(path), record_index, text, context]),
                'source_index': index, 'record_index': record_index, 'surface': surface,
                'synthetic': synthetic, 'text': text, 'context': context,
            })
    result['corpus_sha256'] = fingerprint(result)
    return result


def projected_flags(text, detector, document=False):
    """Map the baseline's visible-text offsets back to the supplied display capture."""
    projected, positions = text, list(range(len(text)))

    def substitute(pattern, selection, flags=0, count=0):
        nonlocal projected, positions
        chunks, offsets, cursor = [], [], 0
        for number, match in enumerate(re.finditer(pattern, projected, flags)):
            if count and number >= count:
                break
            chunks.append(projected[cursor:match.start()])
            offsets.extend(positions[cursor:match.start()])
            start, end = selection(match)
            chunks.append(projected[start:end])
            offsets.extend(positions[start:end])
            cursor = match.end()
        chunks.append(projected[cursor:])
        offsets.extend(positions[cursor:])
        projected, positions = ''.join(chunks), offsets

    if document:
        substitute(r'\A\ufeff?---\s*\n.*?\n---\s*(?:\n|$)', lambda m: (0, 0), re.S, 1)
    substitute(r'<!--.*?-->', lambda m: (0, 0), re.S)

    def wiki_label(match):
        value = match[1]
        offset = value.index('|') + 1 if '|' in value else value.rfind('/') + 1
        return match.start(1) + offset, match.end(1)

    substitute(r'!?\[\[([^\]\n]+)\]\]', wiki_label)
    substitute(r'!?\[([^\]\n]*)\]\([^\n)]*(?:\([^\n)]*\)[^\n)]*)*\)',
               lambda m: m.span(1))
    substitute(r'^\s*\[[^\]\n]+\]:\s+\S+.*$', lambda m: (0, 0), re.M)
    require(projected == visible(text, document), 'baseline_projection_mismatch')
    flags = [[positions[start], positions[end - 1] + 1, kind, term]
             for start, end, kind, term in detector.flags(projected)]
    return flags, len(WORDS.findall(projected))


def rules_fingerprint(detector):
    return fingerprint({'version': 1, 'rows': detector.rows, 'ids': IDS.pattern,
                        'titles': {key: sorted(value) for key, value in detector.titles.items()}})


def build_sample(corpus, detector=None, seed=35, per_group=10):
    """Draw without replacement within each surface, flag stratum and evidence kind."""
    detector = detector or Detector()
    require(type(seed) is int and type(per_group) is int and per_group > 0, 'invalid_sampling_options')
    buckets = collections.defaultdict(list)
    for unit in corpus['units']:
        row = dict(unit)
        row['flags'], row['baseline_words'] = projected_flags(
            row['text'], detector, row['surface'] == 'review')
        row['words'] = row['baseline_words']
        row['capture_words'] = len(WORDS.findall(row['text']))
        buckets[(row['surface'], bool(row['flags']), row['synthetic'])].append(row)
    sample = {'version': 1, 'seed': seed, 'per_group': per_group,
              'manifest_path': corpus['manifest_path'], 'corpus_sha256': corpus['corpus_sha256'],
              'sources': corpus['sources'], 'rules_sha256': rules_fingerprint(detector),
              'groups': [], 'units': []}
    for synthetic in (False, True):
        for surface in SURFACES:
            for flagged in (True, False):
                key = (surface, flagged, synthetic)
                population = sorted(buckets[key], key=lambda u: u['unit_id'])
                rng = random.Random(fingerprint([seed, *key]))
                selected = rng.sample(population, min(per_group, len(population)))
                sample['groups'].append({
                    'surface': surface, 'flagged': flagged, 'synthetic': synthetic,
                    'population': len(population), 'selected': len(selected),
                    'shortage': per_group - len(selected),
                    'population_words': sum(u['words'] for u in population),
                    'population_baseline_words': sum(u['baseline_words'] for u in population),
                    'population_capture_words': sum(u['capture_words'] for u in population),
                    'population_flags': sum(len(u['flags']) for u in population),
                })
                sample['units'].extend(selected)
    sample['sample_sha256'] = fingerprint(sample)
    return sample


def validate_sample(sample, detector=None):
    require(isinstance(sample, dict) and sample.get('version') == 1, 'invalid_sample')
    require(sample.get('sample_sha256') == fingerprint(
        {key: value for key, value in sample.items() if key != 'sample_sha256'}), 'sample_changed')
    detector = detector or Detector()
    require(sample['rules_sha256'] == rules_fingerprint(detector), 'rules_changed')
    corpus = load_corpus(sample['manifest_path'])
    require(corpus['corpus_sha256'] == sample['corpus_sha256'], 'corpus_changed')
    require(build_sample(corpus, detector, sample['seed'], sample['per_group']) == sample,
            'sample_changed')


def blind_packet(sample, reviewer):
    require(reviewer in {'a', 'b'}, 'invalid_reviewer')
    units = [{key: unit[key] for key in ('unit_id', 'surface', 'text', 'context')}
             for unit in sample['units']]
    random.Random(fingerprint([sample['seed'], reviewer])).shuffle(units)
    return {'version': 1, 'reviewer': reviewer, 'brief': BRIEF, 'rubric': RUBRIC,
            'coverage_categories': list(COVERAGE), 'units': units}


def grade_template(sample):
    return {'sample_sha256': sample['sample_sha256'], 'reviewers': [
        {'reviewer': reviewer, 'agent_id': '', 'packet_sha256': fingerprint(blind_packet(sample, reviewer)),
         'brief_sha256': fingerprint(BRIEF), 'independence': {},
         'grades': [{'unit_id': unit['unit_id'], 'complete': False,
                     'coverage': {}, 'spans': []} for unit in sample['units']]}
        for reviewer in ('a', 'b')], 'human': {}}


def span_signature(spans):
    return sorted((s['start'], s['end'], s['verdict'], s['category']) for s in spans)


def validate_spans(spans, text, human=False):
    require(isinstance(spans, list), 'invalid_spans')
    last_end = 0
    for span in sorted(spans, key=lambda s: s.get('start', -1) if isinstance(s, dict) else -1):
        require(isinstance(span, dict), 'invalid_span')
        start, end = span.get('start'), span.get('end')
        require(type(start) is int and type(end) is int and 0 <= start < end <= len(text),
                'invalid_span_bounds')
        require(start >= last_end, 'overlapping_spans')
        last_end = end
        require(span.get('verdict') in ({'leak', 'clear'} if human else {'leak', 'clear', 'ambiguous'}),
                'unresolved_span' if human else 'invalid_verdict')
        require(span.get('category') in COVERAGE and isinstance(span.get('reason'), str)
                and span['reason'].strip(), 'missing_span_evidence')


def _indexed_rows(rows, units, complete=False, human=False):
    require(isinstance(rows, list), 'invalid_grades')
    result = {}
    for row in rows:
        require(isinstance(row, dict) and isinstance(row.get('unit_id'), str), 'invalid_grade')
        key = row['unit_id']
        require(key in units and key not in result, 'duplicate_or_unknown_grade')
        if complete:
            require(row.get('complete') is True, 'incomplete_grade')
            coverage = row.get('coverage')
            require(isinstance(coverage, dict) and set(coverage) == set(COVERAGE)
                    and all(value in {'reviewed', 'absent'} for value in coverage.values()),
                    'incomplete_coverage')
        validate_spans(row.get('spans'), units[key]['text'], human=human)
        result[key] = row
    if complete:
        require(set(result) == set(units), 'missing_grades')
    return result


def compare_reviews(sample, grades):
    require(isinstance(grades, dict) and grades.get('sample_sha256') == sample['sample_sha256'],
            'grades_sample_mismatch')
    units = {unit['unit_id']: unit for unit in sample['units']}
    reviewers = grades.get('reviewers')
    require(isinstance(reviewers, list) and len(reviewers) == 2, 'two_reviewers_required')
    indexed, agents = {}, set()
    for reviewer in reviewers:
        require(isinstance(reviewer, dict), 'invalid_reviewer')
        name, agent = reviewer.get('reviewer'), reviewer.get('agent_id')
        require(name in {'a', 'b'} and name not in indexed, 'duplicate_reviewer')
        require(isinstance(agent, str) and agent.strip() and agent not in agents, 'independent_agents_required')
        agents.add(agent)
        require(reviewer.get('packet_sha256') == fingerprint(blind_packet(sample, name))
                and reviewer.get('brief_sha256') == fingerprint(BRIEF), 'reviewer_packet_mismatch')
        independence = reviewer.get('independence', {})
        require(isinstance(independence, dict)
                and all(independence.get(key) is False for key in (
                    'implemented_detector', 'saw_detector_labels', 'saw_provisional_grades'))
                and independence.get('loaded_context') == ['brief', 'packet'], 'reviewer_not_blind')
        indexed[name] = _indexed_rows(reviewer.get('grades'), units, complete=True)
    agreements, disagreements = set(), set()
    for key in units:
        a, b = indexed['a'][key]['spans'], indexed['b'][key]['spans']
        if span_signature(a) == span_signature(b) and not any(s['verdict'] == 'ambiguous' for s in a):
            agreements.add(key)
        else:
            disagreements.add(key)
    human = grades.get('human', {})
    require(isinstance(human, dict), 'invalid_human_record')
    answers = _indexed_rows(human.get('reviews', []), units, human=True)
    required = set(disagreements)
    selected, expanded = set(), set()
    for synthetic in (False, True):
        for surface in SURFACES:
            pool = sorted(key for key in agreements if units[key]['surface'] == surface
                          and units[key]['synthetic'] == synthetic)
            chosen = random.Random(fingerprint([sample['seed'], surface, synthetic, 'human'])).sample(
                pool, min(2, len(pool)))
            selected.update(chosen)
            if any(key in answers and span_signature(answers[key]['spans']) !=
                   span_signature(indexed['a'][key]['spans']) for key in pool):
                required.update(pool)
                expanded.update(pool)
    required.update(selected)
    return units, indexed, agreements, disagreements, answers, required, selected, expanded


def human_packet(sample, grades):
    units, reviewers, _, disagreements, answers, required, selected, expanded = compare_reviews(sample, grades)
    return {'sample_sha256': sample['sample_sha256'], 'rubric': RUBRIC,
            'instructions': 'Resolve every disagreement and ambiguous span. Check selected agreements. '
                            'Changing an agreement requires checking all agreements on that surface. '
                            'Inspect actual launch briefs and loaded context before confirming separation.',
            'required': [dict(
                unit_id=key, surface=units[key]['surface'], text=units[key]['text'], context=units[key]['context'],
                reviewer_a=reviewers['a'][key]['spans'], reviewer_b=reviewers['b'][key]['spans'],
                reason='disagreement' if key in disagreements else
                       'expanded_agreement' if key in expanded else 'selected_agreement',
                reviewed=key in answers) for key in sorted(required)],
            'agreement_checks': len(selected)}


def sample_summary(sample):
    return {'sample_units': len(sample['units']), 'groups': sample['groups'],
            'unavailable_sources': sum(s['status'] != 'available' for s in sample['sources']),
            'missing_surfaces': [surface for surface in SURFACES if not any(
                g['surface'] == surface and not g['synthetic'] and g['population'] for g in sample['groups'])]}


def _unit_counts(unit, spans):
    leaks = {(s['start'], s['end']) for s in spans if s['verdict'] == 'leak'}
    flags = {(s[0], s[1]) for s in unit['flags']}
    correct = len(flags & leaks)
    return dict(units=1, words=unit['words'], baseline_words=unit['baseline_words'],
                capture_words=unit['capture_words'],
                candidate_flags=len(unit['flags']), correct_flags=correct,
                false_alarms=len(unit['flags']) - correct, missed_leaks=len(leaks) - correct,
                leaks=len(leaks), affected_units=int(bool(leaks)))


def wilson(successes, total):
    if not total:
        return None
    p, z = successes / total, 1.96
    center = (p + z*z/(2*total)) / (1 + z*z/total)
    half = z * math.sqrt(p*(1-p)/total + z*z/(4*total*total)) / (1 + z*z/total)
    return [max(0, center-half), min(1, center+half)]


def fraction_interval(successes, total, population):
    if not total:
        return None
    return [successes/total, successes/total] if total == population else wilson(successes, total)


def _estimate(groups):
    totals = dict.fromkeys(METRICS, 0.0)
    variances = dict.fromkeys(METRICS, 0.0)
    for group in groups:
        n, population = group['selected'], group['population']
        if not population:
            continue
        require(n > 0, 'unsampled_population')
        for metric in METRICS:
            values = group['_values'][metric]
            mean = sum(values) / n
            totals[metric] += population * mean
            if n == population:
                variance = 0.0
            elif n < 2:
                variance = None
            else:
                variance = population**2 * (1 - n/population) * sum(
                    (value-mean)**2 for value in values) / (n*(n-1))
            variances[metric] = (None if variances[metric] is None or variance is None
                                 else variances[metric] + variance)
    population_words = sum(g['population_words'] for g in groups)
    return {'totals': totals,
            'standard_errors': {key: math.sqrt(value) if value is not None else None
                                for key, value in variances.items()},
            'affected_fraction': totals['affected_units']/totals['units'] if totals['units'] else None,
            'leaks_per_1000_words': 1000*totals['leaks']/population_words if population_words else None,
            'precision': totals['correct_flags']/totals['candidate_flags'] if totals['candidate_flags'] else None,
            'recall': totals['correct_flags']/totals['leaks'] if totals['leaks'] else None}


def score_sample(sample, grades, detector=None):
    validate_sample(sample, detector)
    units, reviewers, agreements, disagreements, answers, required, selected, expanded = compare_reviews(sample, grades)
    report = dict(sample_summary(sample), status='awaiting_human',
                  reviewer_agreements=len(agreements), reviewer_disagreements=len(disagreements),
                  selected_agreements=len(selected), expanded_agreements=len(expanded),
                  pending_human_reviews=len(required - answers.keys()))
    report['agreement_checks_by_surface'] = []
    for synthetic in (False, True):
        for surface in SURFACES:
            pool = {key for key in agreements if units[key]['surface'] == surface
                    and units[key]['synthetic'] == synthetic}
            count = len(pool & selected)
            report['agreement_checks_by_surface'].append({
                'surface': surface, 'synthetic': synthetic, 'available': len(pool),
                'selected': count, 'shortage': 2-count, 'expanded': len(pool & expanded)})
    agreement_groups = []
    for group in sample['groups']:
        keys = [key for key, unit in units.items() if unit['surface'] == group['surface']
                and bool(unit['flags']) == group['flagged'] and unit['synthetic'] == group['synthetic']]
        agreed = sum(key in agreements for key in keys)
        agreement_groups.append(dict(group, agreements=agreed, disagreements=len(keys)-agreed,
                                     agreement_fraction=agreed/len(keys) if keys else None,
                                     agreement_wilson_95=fraction_interval(agreed, len(keys), group['population'])))
    report['groups'] = agreement_groups
    if not units:
        report['status'] = 'no_sample'
        return report
    human = grades.get('human', {})
    report['human_confirmations_missing'] = [key for key in ('rubric_confirmed', 'separation_confirmed')
                                             if human.get(key) is not True]
    if report['pending_human_reviews'] or report['human_confirmations_missing']:
        return report
    rows = {key: _unit_counts(unit, answers.get(key, reviewers['a'][key])['spans'])
            for key, unit in units.items()}
    report.update(status='graded', observed={}, estimates={})
    for group in agreement_groups:
        keys = [key for key, unit in units.items() if unit['surface'] == group['surface']
                and bool(unit['flags']) == group['flagged'] and unit['synthetic'] == group['synthetic']]
        group['_values'] = {metric: [rows[key][metric] for key in keys] for metric in METRICS}
        group['observed'] = {metric: sum(values) for metric, values in group['_values'].items()}
        affected, n = group['observed']['affected_units'], len(keys)
        group['affected_fraction_wilson_95'] = fraction_interval(affected, n, group['population'])
        group['estimate'] = _estimate([group])
    for kind, synthetic in (('real', False), ('synthetic', True)):
        groups = [g for g in agreement_groups if g['synthetic'] == synthetic]
        report['observed'][kind] = {metric: sum(g['observed'][metric] for g in groups) for metric in METRICS}
        report['estimates'][kind] = _estimate(groups)
    for group in agreement_groups:
        del group['_values']
    report['uncertainty'] = (
        'Estimates use population/sample weights within each stratum. Standard errors use '
        'between-unit sample variance with finite-population correction; a sampled singleton '
        'has unknown variance. Zero observed variance does not establish no unseen leaks. '
        'Wilson intervals describe unit fractions; a census has no sampling uncertainty. '
        'Semantic grading uncertainty remains. Exact character spans match flags to leaks. '
        'Estimates cover available captured sources only; absent or unavailable routes have '
        'unknown populations. Synthetic evidence is separate. Independence declarations '
        'require human verification against actual launch briefs and loaded context.'
    )
    return report


def private_output_path(path):
    target = Path(path).expanduser().resolve()
    require(target.is_relative_to(PRIVATE_ROOT.resolve())
            and not target.is_relative_to(ROOT.resolve())
            and not any((parent / '.git').exists() for parent in (target.parent, *target.parents)),
            'private_output_required')
    return target


def write_private_files(files, protected):
    targets = [private_output_path(path) for path, _ in files]
    protected = {Path(path).resolve() for path in protected}
    require(len(set(targets)) == len(targets) and not (set(targets) & protected), 'output_overwrites_source')
    require(not any(path.exists() for path in targets), 'output_exists')
    written = []
    try:
        for path, (_, content) in zip(targets, files):
            path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            written.append(path)
            with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as stream:
                json.dump(content, stream, indent=2, ensure_ascii=True)
                stream.write('\n')
    except Exception:
        for path in written:
            path.unlink()
        raise


def export_sample(sample, path):
    target = private_output_path(path)
    protected = [sample['manifest_path']] + [s['path'] for s in sample['sources']]
    write_private_files([(target, sample),
                         (target.with_suffix('.reviewer-a.json'), blind_packet(sample, 'a')),
                         (target.with_suffix('.reviewer-b.json'), blind_packet(sample, 'b')),
                         (target.with_suffix('.grades-template.json'), grade_template(sample))], protected)


def main():
    parser = argparse.ArgumentParser(
        description='Count baseline candidates or audit independently graded display captures.',
        epilog='Private exports must be under ~/.compass/translation/. Sources JSON: '
               '{"sources":[{"surface":"chat","path":"capture.jsonl","format":"jsonl",'
               '"synthetic":false}]}. Paths are relative to the manifest. Text files contain '
               'one full display unit; JSONL records contain text and optional full context. '
               'Surfaces: chat, questions, reports, review, rendered, commands. '
               'Source captures do not establish that an interface was exercised.')
    parser.add_argument('--end', default=dt.datetime.now(dt.timezone.utc).isoformat())
    parser.add_argument('--days', type=int, default=30)
    parser.add_argument('--sample-features', action='store_true')
    parser.add_argument('--audit', action='store_true')
    parser.add_argument('--history', action='store_true')
    parser.add_argument('--self-test', action='store_true')
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument('--sources', type=Path, help='explicit source manifest for a fixed corpus')
    inputs.add_argument('--sample-in', type=Path, help='previously exported private sample')
    parser.add_argument('--sample-out', type=Path, help='export sample and two blind reviewer packets')
    parser.add_argument('--grades', type=Path, help='import two independent grades and human decisions')
    parser.add_argument('--human-out', type=Path, help='export full-context adjudication packet')
    parser.add_argument('--seed', type=int, default=35, help='reproducible sample seed (default: 35)')
    parser.add_argument('--per-group', type=int, default=10, help='units per surface and flag stratum (default: 10)')
    args = parser.parse_args()
    if args.self_test:
        return self_test()
    if args.sources or args.sample_in or args.sample_out or args.grades or args.human_out:
        require(bool(args.sources or args.sample_in), 'sample_source_required')
        require(not args.grades or args.sample_in, 'grades_require_saved_sample')
        require(not args.human_out or args.grades, 'human_packet_requires_grades')
        require(not args.sample_in or not args.sample_out, 'cannot_replace_saved_sample')
        require(not (args.history or args.sample_features), 'incompatible_baseline_options')
        detector = Detector()
        sample = (read_json(args.sample_in) if args.sample_in else
                  build_sample(load_corpus(args.sources), detector, args.seed, args.per_group))
        validate_sample(sample, detector)
        if args.sample_out:
            export_sample(sample, args.sample_out)
        if args.grades:
            grades = read_json(args.grades)
            report = score_sample(sample, grades, detector)
            if args.human_out:
                protected = [sample['manifest_path'], args.sample_in, args.grades]
                protected.extend(s['path'] for s in sample['sources'])
                write_private_files([(args.human_out, human_packet(sample, grades))], protected)
        else:
            report = dict(sample_summary(sample), status='no_new_grades',
                          historical_counts='candidate_counts_only',
                          provisional_grades='excluded_from_accuracy')
        print(json.dumps(report, ensure_ascii=True, indent=2))
        return 0 if report['status'] in {'graded', 'no_new_grades'} else 1
    end = timestamp(args.end)
    if end is None:
        raise ValueError('invalid_end_timestamp')
    start = end-dt.timedelta(days=args.days)
    detector = Detector()
    chat_stats, review_stats = collections.Counter(), collections.Counter()
    try:
        chat = chat_documents(start, end, chat_stats)
    except ValueError:
        if not args.audit:
            raise
        chat = []
        chat_stats['discovery_unavailable'] += 1
    review = review_documents(review_stats)
    output = {'window_start_utc': start.isoformat(), 'window_end_utc': end.isoformat(),
              'dictionary_patterns': len(detector.rows), 'chat_discovery': chat_stats, 'review_discovery': review_stats,
              'chat': measure(chat, detector), 'review': measure(review, detector)}
    if args.history:
        stats = collections.Counter()
        historical = review_documents(stats, historical=True)
        output['review_history_discovery'] = stats
        output['review_history'] = measure(historical, detector)
    if args.sample_features or args.audit:
        population = [(doc, flag) for doc in chat+review for flag in doc['flags']]
        sample = random.Random(35).sample(population, min(40, len(population)))
        output['sample_seed'] = 35
        output['sample_population'] = len(population)
        if args.sample_features:
            output['sample_features'] = [dict(sample_number=i+1, **features(doc, flag)) for i, (doc, flag) in enumerate(sample)]
        if args.audit:
            output['manual_audit'] = {'status': 'no_new_grades', 'requires': '--sources and --sample-out, then --sample-in and --grades'}
            output['provisional_audit'] = audit(chat+review, sample)
            output['provisional_audit']['evidence'] = 'historical_provisional_flag_only_sample'
    print(json.dumps(output, ensure_ascii=True, indent=2))


if __name__ == '__main__':
    try:
        sys.exit(main())
    except AuditError as error:
        print(json.dumps({'status': 'invalid_audit', 'error': str(error)}))
        sys.exit(1)
    except Exception as error:
        print(json.dumps({'error_type': type(error).__name__, 'message': 'analysis_failed_without_exporting_source_details'}))
        sys.exit(1)
