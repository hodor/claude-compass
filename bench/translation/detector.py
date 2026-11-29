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
                result = subprocess.run(['git', '-c', 'safe.directory='+ROOT.as_posix(), 'show', commit+':'+target.relative_to(ROOT).as_posix()], cwd=ROOT, capture_output=True)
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


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--end', default=dt.datetime.now(dt.timezone.utc).isoformat())
    parser.add_argument('--days', type=int, default=30)
    parser.add_argument('--sample-features', action='store_true')
    parser.add_argument('--audit', action='store_true')
    parser.add_argument('--history', action='store_true')
    parser.add_argument('--self-test', action='store_true')
    args = parser.parse_args()
    if args.self_test:
        return self_test()
    end = timestamp(args.end)
    if end is None:
        raise ValueError('invalid_end_timestamp')
    start = end-dt.timedelta(days=args.days)
    detector = Detector()
    chat_stats, review_stats = collections.Counter(), collections.Counter()
    chat = chat_documents(start, end, chat_stats)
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
            output['manual_audit'] = audit(chat+review, sample)
    print(json.dumps(output, ensure_ascii=True, indent=2))


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print(json.dumps({'error_type': type(error).__name__, 'message': 'analysis_failed_without_exporting_source_details'}))
        sys.exit(1)
