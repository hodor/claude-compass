"""Adversarial checks for private sampling and independently graded accuracy."""
import copy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.append(str(Path(__file__).resolve().parents[2] / 'plugin' / 'cli'))

import detector as d
import runtmp

runtmp.install()


class AccuracyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.manifest = self.root / 'sources.json'
        self.detector = d.Detector({})

    def corpus(self, rows):
        sources = []
        for index, row in enumerate(rows):
            surface, texts, *synthetic = row
            path = self.root / ('capture-%d.jsonl' % index)
            path.write_text('\n'.join(json.dumps(
                item if isinstance(item, dict) else {'text': item, 'context': item}
            ) for item in texts), encoding='utf-8')
            sources.append({'surface': surface, 'path': path.name, 'format': 'jsonl',
                            'synthetic': bool(synthetic and synthetic[0])})
        self.manifest.write_text(json.dumps({'sources': sources}), encoding='utf-8')
        return d.load_corpus(self.manifest)

    def sample(self, rows=None, per_group=10):
        corpus = self.corpus(rows or [('chat', ['TASK-123', 'The flux capacitor is ready.'])])
        return d.build_sample(corpus, self.detector, per_group=per_group)

    def grade(self, sample, labels=None):
        labels = labels or {}
        grades = d.grade_template(sample)
        for reviewer in grades['reviewers']:
            reviewer['agent_id'] = 'independent-' + reviewer['reviewer']
            reviewer['independence'] = {
                'implemented_detector': False, 'saw_detector_labels': False,
                'saw_provisional_grades': False, 'loaded_context': ['brief', 'packet'],
            }
            for row in reviewer['grades']:
                row['complete'] = True
                row['coverage'] = {key: 'reviewed' for key in d.COVERAGE}
                row['spans'] = copy.deepcopy(labels.get(row['unit_id'], []))
        grades['human'] = {'rubric_confirmed': True, 'separation_confirmed': True,
                           'reviews': []}
        packet = d.human_packet(sample, grades)
        grades['human']['reviews'] = [
            {'unit_id': row['unit_id'], 'spans': copy.deepcopy(row['reviewer_a'])}
            for row in packet['required']
        ]
        return grades

    def span(self, text, token, verdict='leak', category='unexplained_terms'):
        start = text.index(token)
        return {'start': start, 'end': start + len(token), 'verdict': verdict,
                'category': category, 'reason': 'Synthetic grading evidence.'}

    def score(self, sample, grades):
        return d.score_sample(sample, grades, self.detector)

    def test_original_counting_rules_keep_explained_identifiers_as_candidates(self):
        text = 'Repair the door (TASK-123); decision D-01 (a numbered ruling).'
        self.assertEqual(len(self.detector.flags(text)), 2)
        self.assertEqual(d.visible('---\nx: TASK-123\n---\n[A](TASK-555) `D-01`', True),
                         'A `D-01`')

    def test_selection_is_reproducible_and_population_is_not_sample_size(self):
        corpus = self.corpus([('chat', ['TASK-%03d' % i for i in range(100, 130)] +
                              ['Clear sentence %d.' % i for i in range(30)])])
        first = d.build_sample(corpus, self.detector, seed=91, per_group=4)
        second = d.build_sample(corpus, self.detector, seed=91, per_group=4)
        third = d.build_sample(corpus, self.detector, seed=92, per_group=4)
        self.assertEqual(first, second)
        self.assertNotEqual([u['unit_id'] for u in first['units']],
                            [u['unit_id'] for u in third['units']])
        self.assertEqual(sum(g['population'] for g in first['groups']), 60)
        self.assertEqual(sum(g['selected'] for g in first['groups']), 8)

    def test_empty_groups_and_missing_sources_are_reported(self):
        sample = self.sample([('chat', ['Clear words.'])])
        empty = [g for g in sample['groups'] if not g['synthetic'] and not g['population']]
        self.assertEqual(len(empty), 11)
        self.assertTrue(all(g['shortage'] == 10 for g in empty))
        (self.root / 'capture-0.jsonl').unlink()
        corpus = d.load_corpus(self.manifest)
        self.assertEqual(corpus['sources'][0]['status'], 'unavailable')
        self.assertEqual(corpus['units'], [])

    def test_blind_packet_has_full_context_without_detector_or_provisional_labels(self):
        context = 'Repair the door is the work below.\nTASK-123\nThe door is blue.'
        sample = self.sample([('chat', [{'text': 'TASK-123', 'context': context}])])
        for reviewer in ('a', 'b'):
            packet = d.blind_packet(sample, reviewer)
            self.assertEqual(packet['units'][0]['context'], context)
            self.assertEqual(set(packet['units'][0]), {'unit_id', 'surface', 'text', 'context'})
            self.assertNotIn('AUDIT_FALSE', json.dumps(packet))
            self.assertNotIn('flags', packet)
            self.assertNotIn('groups', packet)

    def test_explained_identifier_is_false_alarm_and_unflagged_leak_is_missed(self):
        sample = self.sample([('chat', ['Repair the door (TASK-123).', 'Use the frobnicator.'])])
        labels = {}
        for unit in sample['units']:
            token = 'TASK-123' if 'TASK-123' in unit['text'] else 'frobnicator'
            labels[unit['unit_id']] = [self.span(unit['text'], token,
                'clear' if token == 'TASK-123' else 'leak',
                'explained_identifiers' if token == 'TASK-123' else 'unexplained_terms')]
        report = self.score(sample, self.grade(sample, labels))
        self.assertEqual(report['status'], 'graded')
        counts = report['observed']['real']
        self.assertEqual((counts['correct_flags'], counts['false_alarms'], counts['missed_leaks']),
                         (0, 1, 1))
        self.assertEqual(counts['affected_units'], 1)

    def test_code_titles_diagrams_and_embedded_text_remain_gradeable(self):
        texts = ['`TASK-123`', '# TASK-123', '```mermaid\nA[TASK-123]\n```',
                 '![TASK-123](picture.png)', '![[private|TASK-123]]']
        sample = self.sample([('rendered', texts)])
        labels = {u['unit_id']: [self.span(u['text'], 'TASK-123')] for u in sample['units']}
        report = self.score(sample, self.grade(sample, labels))
        self.assertEqual(report['observed']['real']['correct_flags'], 5)
        self.assertCountEqual([u['text'] for u in sample['units']], texts)

    def test_projection_preserves_offsets_when_link_destination_repeats_visible_id(self):
        text = '[TASK-123](TASK-123.md) TASK-123'
        sample = self.sample([('review', [text])])
        spans = sample['units'][0]['flags']
        self.assertEqual([(s[0], s[1]) for s in spans], [(1, 9), (24, 32)])

    def test_changed_source_hash_rejects_old_grades_even_outside_sample(self):
        sample = self.sample([('chat', ['TASK-123'] * 20)], per_group=1)
        grades = self.grade(sample)
        path = self.root / 'capture-0.jsonl'
        path.write_bytes(path.read_bytes() + b'\n')
        with self.assertRaisesRegex(d.AuditError, 'corpus_changed'):
            self.score(sample, grades)

    def test_sample_and_rule_tampering_are_rejected(self):
        sample = self.sample()
        grades = self.grade(sample)
        changed = copy.deepcopy(sample)
        changed['groups'][0]['population'] += 1
        with self.assertRaises(d.AuditError):
            self.score(changed, grades)
        self.detector.titles['SPEC-999'] = {'another title'}
        with self.assertRaisesRegex(d.AuditError, 'rules_changed'):
            self.score(sample, grades)

    def test_sources_are_byte_identical_after_sampling_and_scoring(self):
        sample = self.sample()
        before = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in self.root.iterdir()}
        self.score(sample, self.grade(sample))
        after = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in self.root.iterdir()}
        self.assertEqual(before, after)

    def test_duplicate_missing_unknown_or_incomplete_grades_fail(self):
        sample = self.sample()
        for defect in ('duplicate', 'missing', 'unknown', 'incomplete', 'coverage'):
            with self.subTest(defect=defect):
                grades = self.grade(sample)
                rows = grades['reviewers'][0]['grades']
                if defect == 'duplicate':
                    rows.append(copy.deepcopy(rows[0]))
                elif defect == 'missing':
                    rows.pop()
                elif defect == 'unknown':
                    rows[0]['unit_id'] = 'unknown'
                elif defect == 'incomplete':
                    rows[0]['complete'] = False
                else:
                    rows[0]['coverage'].pop('embedded_text')
                with self.assertRaises(d.AuditError):
                    self.score(sample, grades)

    def test_overlapping_out_of_bounds_boolean_and_ambiguous_spans(self):
        sample = self.sample([('chat', ['TASK-123'])])
        unit = sample['units'][0]
        for defect in ('overlap', 'bounds', 'boolean', 'ambiguous'):
            with self.subTest(defect=defect):
                span = self.span(unit['text'], 'TASK-123')
                grades = self.grade(sample, {unit['unit_id']: [span]})
                if defect == 'overlap':
                    grades['reviewers'][0]['grades'][0]['spans'].append(span)
                elif defect == 'bounds':
                    grades['reviewers'][0]['grades'][0]['spans'][0]['end'] = 1000
                elif defect == 'boolean':
                    grades['reviewers'][0]['grades'][0]['spans'][0]['start'] = False
                else:
                    for reviewer in grades['reviewers']:
                        reviewer['grades'][0]['spans'][0]['verdict'] = 'ambiguous'
                    grades['human']['reviews'] = []
                    self.assertEqual(self.score(sample, grades)['status'], 'awaiting_human')
                    continue
                with self.assertRaises(d.AuditError):
                    self.score(sample, grades)

    def test_reviewer_identity_separation_and_packet_binding_are_required(self):
        sample = self.sample()
        for defect in ('same_agent', 'author', 'labels', 'prior', 'context', 'packet'):
            grades = self.grade(sample)
            reviewer = grades['reviewers'][1]
            if defect == 'same_agent':
                reviewer['agent_id'] = grades['reviewers'][0]['agent_id']
            elif defect == 'packet':
                reviewer['packet_sha256'] = '0' * 64
            elif defect == 'context':
                reviewer['independence']['loaded_context'].append('detector.py')
            else:
                key = {'author': 'implemented_detector', 'labels': 'saw_detector_labels',
                       'prior': 'saw_provisional_grades'}[defect]
                reviewer['independence'][key] = True
            with self.subTest(defect=defect), self.assertRaises(d.AuditError):
                self.score(sample, grades)

    def test_disagreement_requires_human_and_changed_agreement_expands_review(self):
        sample = self.sample([('chat', ['TASK-%03d' % i for i in range(100, 106)])])
        grades = self.grade(sample)
        self.assertEqual(len(grades['human']['reviews']), 2)
        unit_id = grades['human']['reviews'][0]['unit_id']
        unit = next(u for u in sample['units'] if u['unit_id'] == unit_id)
        grades['human']['reviews'][0]['spans'] = [self.span(unit['text'], unit['text'])]
        report = self.score(sample, grades)
        self.assertEqual(report['status'], 'awaiting_human')
        self.assertEqual(report['pending_human_reviews'], 4)
        packet = d.human_packet(sample, grades)
        self.assertEqual(len(packet['required']), 6)
        grades = self.grade(sample)
        grades['reviewers'][0]['grades'][0]['spans'] = [
            self.span(sample['units'][0]['text'], sample['units'][0]['text'])]
        grades['human']['reviews'] = []
        self.assertEqual(self.score(sample, grades)['status'], 'awaiting_human')

    def test_human_confirmation_is_required_and_cannot_adjudicate_to_ambiguous(self):
        sample = self.sample([('chat', ['TASK-123'])])
        grades = self.grade(sample)
        grades['human']['rubric_confirmed'] = False
        self.assertEqual(self.score(sample, grades)['status'], 'awaiting_human')
        grades['human']['rubric_confirmed'] = True
        grades['human']['reviews'][0]['spans'] = [self.span('TASK-123', 'TASK-123', 'ambiguous')]
        with self.assertRaises(d.AuditError):
            self.score(sample, grades)

    def test_weighted_counts_correct_unequal_sampling_fractions(self):
        sample = self.sample([('chat', ['TASK-%03d' % i for i in range(100, 120)] +
                              ['A frobnicator.', 'Another frobnicator.'])], per_group=2)
        labels = {u['unit_id']: [self.span(u['text'], u['text'].split('.')[0])]
                  for u in sample['units'] if not u['flags']}
        report = self.score(sample, self.grade(sample, labels))
        estimate = report['estimates']['real']
        self.assertEqual(estimate['totals']['affected_units'], 2)
        self.assertAlmostEqual(estimate['affected_fraction'], 2 / 22)
        self.assertEqual(estimate['totals']['false_alarms'], 20)
        self.assertEqual(estimate['totals']['missed_leaks'], 2)
        self.assertNotEqual(estimate['affected_fraction'], 0.5)

    def test_singleton_sample_has_unknown_variance_and_empty_corpus_is_not_success(self):
        sample = self.sample([('chat', ['TASK-123', 'TASK-124'])], per_group=1)
        report = self.score(sample, self.grade(sample))
        self.assertIsNone(report['estimates']['real']['standard_errors']['false_alarms'])
        empty = d.build_sample(self.corpus([]), self.detector)
        self.assertEqual(self.score(empty, self.grade(empty))['status'], 'no_sample')

    def test_hidden_properties_do_not_dilute_visible_word_rate(self):
        text = '---\nnotes: ' + 'hidden ' * 1000 + '\n---\nTASK-123'
        sample = self.sample([('review', [text])])
        unit = sample['units'][0]
        report = self.score(sample, self.grade(sample, {
            unit['unit_id']: [self.span(text, 'TASK-123')]}))
        self.assertEqual(report['estimates']['real']['leaks_per_1000_words'], 1000)
        self.assertEqual(report['observed']['real']['words'], 1)
        self.assertGreater(report['observed']['real']['capture_words'], 1000)

    def test_finite_population_standard_error_uses_units_and_sampling_fraction(self):
        sample = self.sample([('chat', ['TASK-%03d' % i for i in range(100, 104)])], per_group=2)
        unit = sample['units'][0]
        report = self.score(sample, self.grade(sample, {
            unit['unit_id']: [self.span(unit['text'], unit['text'])]}))
        self.assertEqual(report['estimates']['real']['totals']['leaks'], 2)
        self.assertAlmostEqual(report['estimates']['real']['standard_errors']['leaks'], 2 ** 0.5)

    def test_census_agreement_has_no_sampling_error_and_agreement_shortages_are_explicit(self):
        sample = self.sample([('chat', ['TASK-123'])])
        report = self.score(sample, self.grade(sample))
        group = next(g for g in report['groups'] if g['selected'])
        self.assertEqual(group['agreement_wilson_95'], [1, 1])
        checks = next(g for g in report['agreement_checks_by_surface']
                      if g['surface'] == 'chat' and not g['synthetic'])
        self.assertEqual((checks['available'], checks['selected'], checks['shortage']), (1, 1, 1))

    def test_synthetic_cases_are_separate_from_real_estimates(self):
        sample = self.sample([('chat', ['Clear.']), ('questions', ['TASK-123'], True)])
        report = self.score(sample, self.grade(sample))
        self.assertEqual(report['observed']['real']['candidate_flags'], 0)
        self.assertEqual(report['observed']['synthetic']['candidate_flags'], 1)
        self.assertIn('questions', report['missing_surfaces'])

    def test_no_private_text_paths_or_grading_reasons_in_aggregate(self):
        sample = self.sample([('chat', ['Secret cactus TASK-123'])])
        report = self.score(sample, self.grade(sample))
        encoded = json.dumps(report)
        self.assertNotIn('cactus', encoded)
        self.assertNotIn(str(self.root), encoded)
        self.assertNotIn('Synthetic grading evidence', encoded)

    def test_private_output_rejects_repository_paths_even_under_private_root(self):
        sample = self.sample()
        with self.assertRaisesRegex(d.AuditError, 'private_output_required'):
            d.export_sample(sample, d.ROOT / 'private-sample.json')
        with patch.object(d, 'PRIVATE_ROOT', d.ROOT):
            with self.assertRaisesRegex(d.AuditError, 'private_output_required'):
                d.export_sample(sample, d.ROOT / 'private-sample.json')

    def test_private_output_accepts_home_translation_directory_without_creating_files(self):
        target = d.PRIVATE_ROOT / 'resolver-control.json'
        self.assertEqual(d.private_output_path(target), target.resolve())

    def test_export_preserves_sources_and_writes_blind_packets(self):
        sample = self.sample()

        def synthetic_destination(path):
            target = Path(path).resolve()
            self.assertTrue(target.is_relative_to(self.root))
            return target

        with patch.object(d, 'private_output_path', side_effect=synthetic_destination):
            with self.assertRaisesRegex(d.AuditError, 'output_overwrites_source'):
                d.export_sample(sample, self.root / 'capture-0.jsonl')
            destination = self.root / 'sample.json'
            d.export_sample(sample, destination)
            self.assertEqual(json.loads(destination.read_text(encoding='utf-8')), sample)
            self.assertTrue(destination.with_suffix('.reviewer-a.json').is_file())
            with self.assertRaisesRegex(d.AuditError, 'output_exists'):
                d.export_sample(sample, destination)

    def test_manifest_rejects_duplicate_sources_and_malformed_partial_records(self):
        self.corpus([('chat', ['Clear.'])])
        value = json.loads(self.manifest.read_text(encoding='utf-8'))
        value['sources'].append(value['sources'][0])
        self.manifest.write_text(json.dumps(value), encoding='utf-8')
        with self.assertRaises(d.AuditError):
            d.load_corpus(self.manifest)
        self.corpus([('chat', ['Clear.'])])
        path = self.root / 'capture-0.jsonl'
        path.write_text('{"text":"Clear."}\n{"context":"missing text"}', encoding='utf-8')
        with self.assertRaises(d.AuditError):
            d.load_corpus(self.manifest)

    def test_cli_from_other_directory_rejects_incomplete_grades_without_private_output(self):
        self.corpus([('chat', ['Private cactus TASK-123'])])
        script = Path(d.__file__).resolve()
        sample = d.build_sample(d.load_corpus(self.manifest), d.Detector())
        sample_path = self.root / 'sample.json'
        sample_path.write_text(json.dumps(sample), encoding='utf-8')
        grades_path = self.root / 'grades.json'
        grades_path.write_text(json.dumps(d.grade_template(sample)), encoding='utf-8')
        flags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
        result = subprocess.run([sys.executable, str(script), '--audit', '--sample-in',
                                 str(sample_path), '--grades', str(grades_path)],
                                cwd=self.root, capture_output=True, text=True, creationflags=flags)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn('cactus', result.stdout + result.stderr)
        grades_path.write_text(json.dumps(self.grade(sample)), encoding='utf-8')
        complete = subprocess.run([sys.executable, str(script), '--audit', '--sample-in',
                                   str(sample_path), '--grades', str(grades_path)],
                                  cwd=self.root, capture_output=True, text=True, creationflags=flags)
        self.assertEqual(complete.returncode, 0, complete.stderr)
        self.assertEqual(json.loads(complete.stdout)['status'], 'graded')
        self.assertNotIn('cactus', complete.stdout + complete.stderr)
        no_grades = subprocess.run([sys.executable, str(script), '--audit', '--sources',
                                    str(self.manifest)], cwd=self.root, capture_output=True,
                                   text=True, creationflags=flags)
        self.assertEqual(no_grades.returncode, 0, no_grades.stderr)
        self.assertEqual(json.loads(no_grades.stdout)['status'], 'no_new_grades')


if __name__ == '__main__':
    unittest.main()
