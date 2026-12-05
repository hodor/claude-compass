"""Evidence pack builder and mechanical drafter behind `conventions mine`.

Reads one repository two ways and writes only into the project's own vault.
The tree pass parses every tracked Python file with `ast` and counts, per
folder, the shape of each function and class name (snake_case, camelCase,
PascalCase or other) and whether each function name starts with a verb, both
with their measured strength. The history pass reads the git log and
classifies each commit subject as a rename or a style fix, recording the
short sha. A folder whose dominant shape or verb-first rate sits below the
consistency threshold, or that holds fewer names than the minimum sample, is
recorded in the pack as "no convention here" and never drafted as a rule; a
folder at or above the threshold yields one draft entry per finding, written
under the vault's conventions folder with evidence links and status draft.
The pack itself is printed and written under the vault's scratch, so the
mining agent and the human's one gate read the same evidence the drafts cite.

The threshold and the minimum sample size are constants here, not prose an
agent optimizes toward: they decide what becomes a draft, and the pack names
them up front, so the human checks the call instead of trusting it.

The mined repository is never written to: the run's only writes are the pack
file under `.compass/tmp/` and the draft entries under
`.compass/conventions/`, both reached through the vault lookup.
"""

import ast
import datetime
import os
import re
import subprocess
from pathlib import Path

import convlib
import vaultlib

# The consistency threshold a folder must meet before its dominant shape or
# verb-first rate becomes a draft entry, and the smallest sample that can
# support a call. A folder below either is "no convention here".
THRESHOLD = 0.75
MIN_NAMES = 3

# The vault-relative path of the evidence pack file.
PACK_PARTS = ('tmp', 'convmine', 'evidence-pack.md')

# The history-pass error for a repository that is a git work tree with no
# commits: a normal empty state, not a failure.
NO_HISTORY = 'no history'

RENAME_WORD = re.compile(r'\brenam(?:e|ed|es|ing)\b')
STYLE_WORD = re.compile(
    r'\b(?:style|styling|format|formatting|whitespace|spacing|indent'
    r'|indentation|lint)\b')

SHAPE_DISPLAY = {
    'snake': 'snake_case',
    'camel': 'camelCase',
    'pascal': 'PascalCase',
    'other': 'other',
}

# The file-name slug per draft kind, appended after the CONV id.
SLUGS = {'case': 'identifier-case', 'verb': 'verb-first'}

# Common verb stems a function name may open with. The list is deliberately
# small and ordinary: a name opening with a noun, an adjective or a domain
# word counts against the convention, which is what the measurement is for.
VERBS = frozenset(
    'add apply assert back build cache check clean clear close collect '
    'compare compile compute convert copy count create delete deny draw '
    'drop dump emit ensure escape export extract fetch filter find fix '
    'flush fold format free gather generate get group grow guard guess '
    'handle has have hold import index init insert install is join keep '
    'kill limit list load lock log look lower make map match measure '
    'merge move name normalize open parse pass peek pop prepare print '
    'process prune push put query quote raise read record reduce '
    'refactor register reject remove rename render replace report require '
    'reset resolve restore retry return run save scan schedule search '
    'select send set settle show skip sort split start stop store strip '
    'swap switch sync take test throw track trim try unpack update '
    'upgrade use validate verify wait walk warn watch wipe write yield'.split()
)


def _git(repo, *args):
    """One git call started in `repo` with the repository-locating
    variables removed from the inherited environment, or None when git
    cannot be run at all. Never raises.

    `GIT_DIR` and `GIT_WORK_TREE` name a repository and a work tree of
    their own, and git obeys them over the working directory, so a
    caller whose environment carries them would make the call read that
    other repository's history. Both are dropped before the call and the
    working directory is the named repository, which pins the call to
    the repository it was asked to read."""
    env = {key: value for key, value in os.environ.items()
           if key not in ('GIT_DIR', 'GIT_WORK_TREE')}
    try:
        return subprocess.run(
            ['git', *args],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding='utf-8',
            errors='replace',
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            cwd=str(repo),
            env=env,
        )
    except OSError:
        return None


def _short(sha):
    """The first seven characters of a commit sha, the form the pack and
    the draft evidence print."""
    return str(sha)[:7]


def _classify(subject):
    """The kind of one commit subject: `rename`, `style` or None. The
    rename word wins when both match."""
    if RENAME_WORD.search(subject):
        return 'rename'
    if STYLE_WORD.search(subject):
        return 'style'
    return None


def _history_rows(repo):
    """`(rows, error)` for the repository's commits: one `(short sha,
    subject, kind)` tuple per commit in log order, or an error message
    when the path is not a git work tree, has no commits, or git cannot
    be read."""
    proc = _git(repo, 'rev-parse', '--is-inside-work-tree')
    if proc is None:
        return None, 'git cannot be run to read the repository'
    if proc.returncode != 0 or proc.stdout.strip() != 'true':
        return None, f'{Path(repo).resolve()} is not a git repository'
    proc = _git(repo, 'rev-parse', '--verify', 'HEAD')
    if proc is None:
        return None, 'git cannot be run to read the repository'
    if proc.returncode != 0:
        return None, NO_HISTORY
    proc = _git(repo, 'log', '--format=%H%x09%s')
    if proc is None or proc.returncode != 0:
        return None, 'git log cannot be read'
    rows = []
    for line in proc.stdout.splitlines():
        sha, separator, subject = line.partition('\t')
        if separator and sha.strip():
            rows.append(
                (_short(sha.strip()), subject.strip(),
                 _classify(subject)))
    return rows, None


def _rglob_python(repo):
    """The Python files under `repo` by directory walk, skipping `.git`
    internals; the fallback when git cannot enumerate them. Names are
    repository-relative with forward slashes."""
    root = Path(repo)
    found = []
    for path in root.rglob('*.py'):
        if '.git' in path.relative_to(root).parts:
            continue
        found.append(path.relative_to(root).as_posix())
    return found


def _tracked_python(repo):
    """Every Python file git tracks under `repo`, repository-relative,
    or the directory-walk fallback when `git ls-files` cannot answer."""
    proc = _git(repo, '-c', 'core.quotepath=off', 'ls-files', '-z')
    if proc is not None and proc.returncode == 0:
        names = [token.strip() for token in proc.stdout.split('\0')]
        return [name for name in names if name.endswith('.py')]
    return _rglob_python(repo)


def _outside_repo(root, rel, resolved_root):
    """Whether the tracked path `rel` resolves to a target outside the
    repository, the case of a tracked symlink pointing at a file the
    repository does not hold. The tree pass must not read through it."""
    try:
        target = (root / rel).resolve()
    except (OSError, RuntimeError):
        return True
    try:
        target.relative_to(resolved_root)
    except ValueError:
        return True
    return False


def _shape_of(name):
    """The identifier shape of one name: snake, camel, pascal or other.

    A name starting with an underscore is a private helper and carries no
    convention signal, so it is other. A single lowercase word counts as
    snake, the shape it shares with underscored names."""
    if name.startswith('_'):
        return 'other'
    if re.fullmatch(r'[a-z0-9]+(?:_[a-z0-9]+)*', name):
        return 'snake'
    if (re.fullmatch(r'[a-z][a-zA-Z0-9]*', name)
            and any(char.isupper() for char in name)):
        return 'camel'
    if (re.fullmatch(r'[A-Z][a-zA-Z0-9]*', name)
            and any(char.islower() for char in name)):
        return 'pascal'
    return 'other'


def _words_of(name):
    """The words inside one identifier: snake names split on underscores,
    camel and pascal names on lowercase to uppercase boundaries."""
    if '_' in name:
        return [part for part in name.split('_') if part]
    words = []
    current = ''
    for char in name:
        if char.isupper() and current:
            words.append(current)
            current = char
        else:
            current += char
    if current:
        words.append(current)
    return words


def _first_word(name):
    """The first word of one identifier name, lowercased; the empty
    string for a name that splits into nothing."""
    words = _words_of(name)
    return words[0].lower() if words else ''


def _is_verb(name):
    """Whether a function name opens with a verb from the shared list."""
    return _first_word(name) in VERBS


def _record_name(stats, rel, name, lineno, verb):
    """Fold one def or class name into its folder's counts, skipping the
    underscore names that carry no convention signal."""
    if name.startswith('_'):
        return
    shape = _shape_of(name)
    stats['total'] += 1
    stats['shapes'][shape] = stats['shapes'].get(shape, 0) + 1
    if verb:
        stats['funcs'] += 1
        if _is_verb(name):
            stats['verb_first'] += 1
    stats['samples'].append((rel, lineno, name, shape, verb))


def _analyze_files(repo, names):
    """`(folders, parsed)` for the tracked Python files: per folder the
    name counts by shape, the verb-first count and one evidence sample
    per name, skipping any tracked path whose resolved target sits
    outside the repository; `parsed` is the number of files the tree
    pass read."""
    root = Path(repo)
    resolved_root = root.resolve()
    folders = {}
    parsed = 0
    for rel in sorted(names):
        if _outside_repo(root, rel, resolved_root):
            continue
        try:
            source = (root / rel).read_text(encoding='utf-8-sig')
        except (OSError, ValueError):
            continue
        try:
            tree = ast.parse(source)
        except (SyntaxError, ValueError):
            continue
        parsed += 1
        folder = Path(rel).parent.as_posix() or '.'
        stats = folders.setdefault(folder, {
            'total': 0,
            'shapes': {},
            'verb_first': 0,
            'funcs': 0,
            'samples': [],
        })
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                _record_name(stats, rel, node.name, node.lineno, True)
            elif isinstance(node, ast.ClassDef):
                _record_name(stats, rel, node.name, node.lineno, False)
    return folders, parsed


def _case_finding(stats):
    """`(shape, count, total, ratio)` of the folder's dominant name
    shape, or None when the sample is too small to judge."""
    total = stats['total']
    if total < MIN_NAMES:
        return None
    shape, count = max(stats['shapes'].items(),
                       key=lambda pair: pair[1])
    return shape, count, total, count / total


def _verb_finding(stats):
    """`(count, total, ratio)` of the folder's verb-first function
    names, or None when the sample is too small to judge."""
    total = stats['funcs']
    if total < MIN_NAMES:
        return None
    return stats['verb_first'], total, stats['verb_first'] / total


def _candidates(folders):
    """One candidate per measured folder and kind: the identifier-case
    candidate and the verb-first candidate, each carrying its measured
    strength, its evidence lines and whether it clears the threshold. A
    folder with too few names yields a `too_small` candidate instead of
    a finding, so the pack still names it."""
    candidates = []
    for folder in sorted(folders):
        stats = folders[folder]
        path_glob = '*.py' if folder == '.' else f'{folder}/*.py'
        finding = _case_finding(stats)
        if finding is None:
            if stats['total']:
                candidates.append({'kind': 'case', 'folder': folder,
                                   'too_small': True,
                                   'total': stats['total']})
        else:
            shape, count, total, ratio = finding
            display = SHAPE_DISPLAY.get(shape, shape)
            candidates.append({
                'kind': 'case',
                'folder': folder,
                'drafted': ratio >= THRESHOLD,
                'count': count,
                'total': total,
                'ratio': ratio,
                'display': display,
                'minority': [
                    (SHAPE_DISPLAY.get(other, other), number)
                    for other, number in sorted(stats['shapes'].items())
                    if other != shape],
                'title': f'{display} names in {folder}/',
                'summary': f'Names defined in {folder}/ use {display}',
                'paths': [path_glob],
                'tier': 'mechanical',
                'area': 'code-style',
                'tags': ['naming', 'python', display],
                'body': (
                    f'Names defined in {folder}/ are written in '
                    f'{display}. The measured strength is {count} of '
                    f'{total} ({ratio:.3f}); the consistency threshold '
                    f'is {THRESHOLD}. Minority shapes are marked in the '
                    f'evidence below.'),
                'evidence': [
                    (rel, lineno, name,
                     '' if s == shape
                     else f'({SHAPE_DISPLAY.get(s, s)})')
                    for rel, lineno, name, s, _verb in stats['samples']],
            })
        verb_finding = _verb_finding(stats)
        if verb_finding is None:
            if stats['funcs']:
                candidates.append({'kind': 'verb', 'folder': folder,
                                   'too_small': True,
                                   'total': stats['funcs']})
        else:
            verb_count, verb_total, verb_ratio = verb_finding
            candidates.append({
                'kind': 'verb',
                'folder': folder,
                'drafted': verb_ratio >= THRESHOLD,
                'count': verb_count,
                'total': verb_total,
                'ratio': verb_ratio,
                'title': f'verb-first function names in {folder}/',
                'summary': f'Function names in {folder}/ start with a verb',
                'paths': [path_glob],
                'tier': 'mechanical',
                'area': 'code-style',
                'tags': ['naming', 'python', 'verb-first'],
                'body': (
                    f'Function names in {folder}/ start with a verb. '
                    f'The measured strength is {verb_count} of '
                    f'{verb_total} ({verb_ratio:.3f}); the consistency '
                    f'threshold is {THRESHOLD}. Names that start '
                    f'elsewhere are marked in the evidence below.'),
                'evidence': [
                    (rel, lineno, name,
                     '' if _is_verb(name)
                     else '(does not start with a verb)')
                    for rel, lineno, name, _shape, verb
                    in stats['samples']
                    if verb],
            })
    return candidates


def _case_line(candidate):
    """One pack line for an identifier-case candidate."""
    folder = candidate['folder']
    if candidate.get('too_small'):
        return (f'- {folder}: no convention here (only '
                f"{candidate['total']} names)")
    if candidate['drafted']:
        return (f'- {folder}: {candidate["display"]} '
                f"({candidate['count']} of {candidate['total']}, "
                f"{candidate['ratio']:.3f}) - drafted as "
                f"{candidate['id']}")
    minority = ', '.join(
        f'{display} {number}'
        for display, number in candidate['minority'])
    return (f'- {folder}: no convention here ({candidate["display"]} '
            f"{candidate['count']} of {candidate['total']}"
            + (f', {minority}' if minority else '') + ')')


def _verb_line(candidate):
    """One pack line for a verb-first candidate."""
    folder = candidate['folder']
    if candidate.get('too_small'):
        return (f'- {folder}: no convention here (only '
                f"{candidate['total']} function names)")
    if candidate['drafted']:
        return (f'- {folder}: verb-first ({candidate["count"]} of '
                f"{candidate['total']}, {candidate['ratio']:.3f}) - "
                f"drafted as {candidate['id']}")
    return (f'- {folder}: no convention here ({candidate["count"]} of '
            f"{candidate['total']} function names start with a verb)")


def _pack_text(repo, parsed, history, candidates):
    """The evidence pack as text: the measured per-folder findings, the
    rename and style-fix commits with their shas, and the drafted
    entries by id and path."""
    lines = [f'Evidence pack for {Path(repo).resolve()}']
    lines.append('')
    if not candidates:
        lines.append(
            f'Tree pass over {parsed} tracked Python files found no '
            f'names to judge.')
    else:
        lines.append(
            f'Tree pass over {parsed} tracked Python files. A folder '
            f'with fewer than {MIN_NAMES} names or a strength below '
            f'{THRESHOLD} is recorded as "no convention here" and '
            f'never drafted.')
        lines.append('')
        lines.append('## Identifier case by folder')
        for candidate in candidates:
            if candidate['kind'] == 'case':
                lines.append(_case_line(candidate))
        lines.append('')
        lines.append('## Verb-first function names by folder')
        for candidate in candidates:
            if candidate['kind'] == 'verb':
                lines.append(_verb_line(candidate))
    lines.append('')
    renames = [row for row in history if row[2] == 'rename']
    styles = [row for row in history if row[2] == 'style']
    if renames:
        lines.append('## Rename commits')
        for sha, subject, _kind in renames:
            lines.append(f'- {sha} {subject}')
        lines.append('')
    if styles:
        lines.append('## Style-fix commits')
        for sha, subject, _kind in styles:
            lines.append(f'- {sha} {subject}')
        lines.append('')
    if history and not renames and not styles:
        lines.append(
            'History pass: no commit classifies as a rename or a style '
            'fix.')
        lines.append('')
    drafted = [candidate for candidate in candidates
               if candidate.get('drafted')]
    if drafted:
        lines.append('## Drafted entries')
        for candidate in drafted:
            lines.append(
                f"- {candidate['id']} "
                f".compass/conventions/{candidate['filename']} "
                f"({candidate['folder']}): {candidate['summary']}")
    return '\n'.join(lines) + '\n'


def _next_ids(vault_root, count):
    """The next `count` CONV ids after the highest number the store
    holds, never renumbering an existing entry."""
    store = convlib.store_dir(vault_root)
    highest = 0
    if store.is_dir():
        for path in store.glob('*.md'):
            match = convlib.CONV_ID.match(path.name)
            if match:
                number = int(match.group(1).split('-', 1)[1])
                highest = max(highest, number)
    return [f'CONV-{number:03d}'
            for number in range(highest + 1, highest + 1 + count)]


def _assign_ids(candidates, ids):
    """Hand one allocated id and file name to each drafted candidate,
    in folder order, and returns the drafted list."""
    drafted = [candidate for candidate in candidates
               if candidate.get('drafted')]
    for candidate, conv_id in zip(drafted, ids):
        candidate['id'] = conv_id
        candidate['filename'] = f"{conv_id}-{SLUGS[candidate['kind']]}.md"
    return drafted


def _today():
    """Today's date as the created and updated stamp of a new entry."""
    return datetime.date.today().isoformat()


def _entry_text(candidate, today):
    """The full text of one draft entry: the entry schema's frontmatter
    with status draft, the rule body, and one evidence line per name."""
    tags = ', '.join(candidate['tags'])
    lines = [
        '---',
        f"title: {vaultlib.yaml_double_quote(candidate['title'])}",
        'type: convention',
        'status: draft',
        f"tier: {candidate['tier']}",
        f"paths: [{', '.join(candidate['paths'])}]",
        f"area: {candidate['area']}",
        f'tags: [{tags}]',
        f"summary: {vaultlib.yaml_double_quote(candidate['summary'])}",
        f"id: {candidate['id']}",
        f'created: {today}',
        f'updated: {today}',
        '---',
        '',
        candidate['body'],
        '',
        'Evidence:',
    ]
    for rel, lineno, name, mark in candidate['evidence']:
        line = f'- {rel}:{lineno} `{name}`'
        if mark:
            line += f' {mark}'
        lines.append(line)
    return '\n'.join(lines) + '\n'


def _write_pack(vault_root, pack):
    """Write the pack under the vault's scratch and return its path."""
    path = Path(vault_root).joinpath(*PACK_PARTS)
    path.parent.mkdir(parents=True, exist_ok=True)
    vaultlib.write_text_lf(path, pack)
    return path


def _write_drafts(vault_root, drafted, today):
    """Write each drafted entry under the store; returns the error
    messages, empty when every write landed."""
    store = convlib.store_dir(vault_root)
    errors = []
    try:
        store.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return [f'cannot create the store {store}: {exc}']
    for candidate in drafted:
        path = store / candidate['filename']
        try:
            vaultlib.write_text_lf(path, _entry_text(candidate, today))
        except OSError as exc:
            errors.append(f'cannot write {path.name}: {exc}')
    return errors


def mine(repo, vault_root, out, err):
    """Build the evidence pack for `repo` and draft the mechanical
    entries it settles.

    Prints the pack to `out`, writes it under the vault's scratch and
    the drafted entries under the vault's store, and returns the exit
    code: 0 for a completed run (a repository with no commit history
    completes with a pack and no drafts), 1 for a path that is not a
    readable git repository or a vault the run cannot write."""
    repo = Path(repo)
    if not repo.is_dir():
        err.write(f'compass conventions mine: {repo} is not a directory\n')
        return 1
    history, error = _history_rows(repo)
    if error == NO_HISTORY:
        pack = (f'Evidence pack for {repo.resolve()}: the repository has '
                f'no commit history, so there is nothing to mine and no '
                f'entries are drafted.\n')
        try:
            _write_pack(vault_root, pack)
        except OSError as exc:
            err.write(f'compass conventions mine: cannot write the pack: '
                      f'{exc}\n')
            return 1
        out.write(pack)
        return 0
    if error:
        err.write(f'compass conventions mine: {error}\n')
        return 1
    names = _tracked_python(repo)
    folders, parsed = _analyze_files(repo, names)
    candidates = _candidates(folders)
    drafted = _assign_ids(
        candidates,
        _next_ids(vault_root,
                  len([c for c in candidates if c.get('drafted')])))
    pack = _pack_text(repo, parsed, history, candidates)
    try:
        _write_pack(vault_root, pack)
    except OSError as exc:
        err.write(f'compass conventions mine: cannot write the pack: '
                  f'{exc}\n')
        return 1
    errors = _write_drafts(vault_root, drafted, _today())
    for message in errors:
        err.write(f'compass conventions mine: {message}\n')
    if errors:
        return 1
    out.write(pack)
    return 0
