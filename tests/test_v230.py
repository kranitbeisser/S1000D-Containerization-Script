"""Tests for v2.3.0: transactional publication, group conflicts, references and configuration."""
import hashlib
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_critical_fixes as critical  # noqa: E402
from test_critical_fixes import SCRIPT, app, assertion, module, name, ref  # noqa: E402

# Runs the script, but ends the process without any cleanup at the n-th file system step.
CRASHING_RUN = '''
import importlib.util, os, sys
from pathlib import Path
script, limit = sys.argv[1], int(sys.argv[2])
spec = importlib.util.spec_from_file_location('crashing', script)
app = importlib.util.module_from_spec(spec); sys.modules['crashing'] = app; spec.loader.exec_module(app)
steps = [0]
def crash_before(owner, attribute):
    original = getattr(owner, attribute)
    def wrapper(*args, **kwargs):
        steps[0] += 1
        if steps[0] == limit:
            os._exit(99)
        return original(*args, **kwargs)
    setattr(owner, attribute, wrapper)
for owner, attribute in ((Path, 'rename'), (Path, 'mkdir'), (Path, 'unlink'), (os, 'replace'), (app.shutil, 'rmtree')):
    crash_before(owner, attribute)
sys.argv = [script] + sys.argv[3:]
app.main()
'''

MIXED = f'<applic><displayText><simplePara>Only MK9</simplePara></displayText></applic>'


class Base(unittest.TestCase):
    setUp = critical.CriticalFixTests.setUp
    run_files = critical.CriticalFixTests.run_files
    problems = critical.CriticalFixTests.problems
    published = critical.CriticalFixTests.published
    container_applic = critical.CriticalFixTests.container_applic

    def assert_ok(self, result):
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def snapshot(self):
        return {str(p.relative_to(self.out)): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in self.out.rglob('*') if p.is_file()}


class TransactionTests(Base):
    def test_crash_at_every_step_never_leaves_mixed_output(self):
        files = {name(): module(), name(info='300'): module(ref(), info='300')}
        self.assert_ok(self.run_files(files))
        old = self.snapshot()
        self.assert_ok(self.run_files({name(): module(title='New')}))
        new = self.snapshot()
        self.assertNotEqual(old, new)

        seen = set()
        for limit in range(1, 60):
            self.assert_ok(self.run_files({name(): module()}))
            self.assertEqual(self.snapshot(), old)
            (self.source / name()).write_bytes(module(title='New').encode('utf-8'))
            crashed = subprocess.run(
                [sys.executable, '-c', CRASHING_RUN, str(SCRIPT), str(limit), str(self.source), str(self.out),
                 '--config', str(self.root / 'config.json'), '--logs_dir', str(self.root / 'logs')],
                capture_output=True, text=True)
            if crashed.returncode == 0:
                break
            self.assertEqual(crashed.returncode, 99, crashed.stdout + crashed.stderr)
            with app.output_lock(self.out.resolve()):
                app.recover_interrupted_run(self.out.resolve())
            # Before the journal exists, a leftover temporary journal file is harmless.
            state = {k: v for k, v in self.snapshot().items() if not k.startswith('.publish')}
            self.assertIn(state, (old, new), f'mixed output after crash at step {limit}')
            self.assertEqual([p.name for p in self.out.iterdir() if p.is_dir() and p.name.startswith('.')], [])
            seen.add('old' if state == old else 'new')
        self.assertEqual(seen, {'old', 'new'})
        self.assertGreater(limit, 12)

    def test_second_run_on_same_output_is_rejected(self):
        self.out.mkdir()
        with app.output_lock(self.out.resolve()):
            result = self.run_files({name(): module()})
        self.assertEqual(result.returncode, 1)
        self.assertIn('Another run is using', result.stdout)
        self.assertEqual(list(self.out.rglob('*.xml')), [])
        self.assert_ok(self.run_files({}))

    def test_changed_input_and_lost_files_block_publication(self):
        for path in (self.source / name(), self.source / name(info='300')):
            path.write_text(module(), encoding='utf-8')
        infos, _ = app.scan_input(self.source)
        staged = {k: self.root / k for k in ('unchanged', 'changed', 'new_container')}
        for path in staged.values():
            path.mkdir()
        (staged['unchanged'] / name()).write_text('x')
        (self.source / name()).write_text(module(title='edited'), encoding='utf-8')
        problems = app.verify_staged_output(infos, set(), [], staged)
        self.assertEqual(len(problems), 2)
        self.assertIn(f"{name(info='300')}: missing from the output", problems)

    def test_read_only_input_can_be_published_twice(self):
        (self.source / name()).write_text(module(), encoding='utf-8')
        os.chmod(self.source / name(), 0o444)
        self.assert_ok(self.run_files({}))
        self.assert_ok(self.run_files({}))
        self.assertEqual({p.name for p in self.out.iterdir()}, {'01_unchanged', '02_changed_reference', '04_new_container'})


class GroupTests(Base):
    def secured(self, level, dcv='A', extra='', restrictions=''):
        return module(dcv=dcv).replace('<dmStatus>', f'<dmStatus><security securityClassification="{level}"{extra}/>{restrictions}')

    def test_strictest_classification_wins(self):
        self.assert_ok(self.run_files({name(): self.secured('01'), name(dcv='B'): self.secured('05', 'B')}))
        security = self.published('04_new_container', name('A000', 'Z')).find('.//security')
        self.assertEqual(security.get('securityClassification'), '05')

    def test_conflicts_abort_or_skip_the_group(self):
        restricted = ('<dataRestrictions><restrictionInstructions><dataDistribution>Secret</dataDistribution>'
                      '</restrictionInstructions></dataRestrictions>')
        cases = {
            'caveat': self.secured('01', 'B', ' caveat="cv51"'),
            'restrictions': self.secured('01', 'B', restrictions=restricted),
            'text only': module(dcv='B', applic=MIXED),
            'missing': module(dcv='B', applic=''),
            'operator': module(dcv='B', applic=f'<applic><evaluate andOr="xor">{assertion("X")}</evaluate></applic>'),
        }
        user = module(ref(), info='300')
        for label, second in cases.items():
            with self.subTest(label):
                files = {name(): self.secured('01'), name(dcv='B'): second, name(info='300'): user}
                result = self.run_files(files)
                self.assertEqual(result.returncode, 1)
                self.assertEqual(self.problems(), {('ERROR', 'GROUP_CONFLICT')})
                self.assertEqual(list(self.out.rglob('*.xml')), [])

        self.assert_ok(self.run_files(files, {'on_group_conflict': 'skip_group'}))
        self.assertEqual(self.problems(), {('WARNING', 'GROUP_CONFLICT')})
        self.assertEqual([p.name for p in (self.out / '04_new_container').iterdir()], [name('A000', 'Z', '300')])
        self.assertTrue((self.out / '01_unchanged' / name(info='300')).exists())

    def test_existing_container_issue_continues(self):
        files = {name(): module(), name('A000', 'Z', issue='004'):
                 module(f'<container><refs>{ref()}</refs></container>', sdc='A000', dcv='Z'),
                 name(info='300'): module(ref(sdc='A000', dcv='Z', issue='004'), info='300')}
        self.assert_ok(self.run_files(files, {'remove_issue_info_from_content_refs': False}))
        root = self.published('04_new_container', name('A000', 'Z', issue='005'))
        self.assertEqual(root.find('.//dmIdent/issueInfo').get('issueNumber'), '005')
        self.assertEqual(root.find('.//dmStatus').get('issueType'), 'revised')
        user = self.published('02_changed_reference', name(info='300'))
        self.assertEqual(user.find('.//content//issueInfo').get('issueNumber'), '005')
        self.assert_ok(self.run_files({}, {'existing_container_issue': 'configured'}))
        self.assertTrue((self.out / '04_new_container' / name('A000', 'Z')).exists())

    def test_metadata_keeps_entities_and_mixed_text(self):
        restriction = ('<dataRestrictions><restrictionInstructions><dataDistribution>To <emphasis>all</emphasis> '
                       '<emphasis>users</emphasis>.</dataDistribution></restrictionInstructions></dataRestrictions>')
        data = module(title='&co; pump', doctype='<!DOCTYPE dmodule [<!ENTITY co "ACME">]>\n')
        self.assert_ok(self.run_files({name(): data.replace('<dmStatus>', '<dmStatus>' + restriction)}))
        root = self.published('04_new_container', name('A000', 'Z'))
        self.assertEqual(root.findtext('.//techName'), 'ACME pump')
        self.assertEqual(''.join(root.find('.//dataDistribution').itertext()), 'To all users.')

    def test_configured_status_elements_are_kept_only_if_identical(self):
        def data(dcv, code):
            return module(dcv=dcv).replace('</dmStatus>', f'<systemBreakdownCode>{code}</systemBreakdownCode>'
                                                          '<remarks><simplePara>R</simplePara></remarks></dmStatus>')
        self.assert_ok(self.run_files({name(): data('A', 'x'), name(dcv='B'): data('B', 'y')},
                                      {'preserve_status_elements': ['systemBreakdownCode', 'remarks']}))
        status = self.published('04_new_container', name('A000', 'Z')).find('.//dmStatus')
        self.assertIsNone(status.find('systemBreakdownCode'))
        self.assertEqual(status[-1].tag, 'remarks')


class ReferenceTests(Base):
    def test_only_members_are_retargeted_and_fragments_stay(self):
        fragment = ref().replace('<dmRef>', '<dmRef referredFragment="fig-1">')
        files = {name(): module(), name(info='300'): module(ref(dcv='Q') + fragment + ref(), info='300')}
        self.assert_ok(self.run_files(files))
        codes = self.published('02_changed_reference', name(info='300')).findall('.//content//dmCode')
        self.assertEqual([c.get('disassyCodeVariant') for c in codes], ['Q', 'A', 'Z'])
        self.assertEqual(self.problems(), {('WARNING', 'PREEXISTING_BROKEN_LINK')})
        self.assert_ok(self.run_files({}, {'retarget_fragment_refs': True}))
        refs = self.published('02_changed_reference', name(info='300')).findall('.//content//dmRef')
        self.assertEqual([(r.find('.//dmCode').get('disassyCodeVariant'), r.get('referredFragment')) for r in refs],
                         [('Q', None), ('Z', None), ('Z', None)])

    def test_address_items_describe_the_container(self):
        items = ('<dmRefAddressItems><dmTitle><techName>Old</techName></dmTitle>'
                 '<issueDate year="2001" month="01" day="01"/></dmRefAddressItems></dmRef>')
        files = {name(): module(title='First'), name(dcv='B'): module(dcv='B', title='Old'),
                 name(info='300'): module(ref(dcv='B').replace('</dmRef>', items), info='300')}
        self.assert_ok(self.run_files(files))
        found = self.published('02_changed_reference', name(info='300')).find('.//dmRefAddressItems')
        self.assertEqual(found.findtext('.//techName'), 'First')
        self.assertEqual(found.find('issueDate').get('year'), '2025')

    def test_publication_module_references_are_optional(self):
        pm = 'PMC-MODEL-C3002-EPWG1-00_001-00_en-US.xml'
        content = f'<pm><content><pmEntry>{ref(issue="001")}{ref(dcv="B")}</pmEntry></content></pm>'
        files = {name(): module(), name(dcv='B'): module(dcv='B'), pm: content}
        self.assert_ok(self.run_files(files))
        self.assertTrue((self.out / '01_unchanged' / pm).exists())
        self.assert_ok(self.run_files({}, {'update_pm_references': True}))
        refs = self.published('02_changed_reference', pm).findall('.//dmRef')
        self.assertEqual([r.find('.//dmCode').get('disassyCodeVariant') for r in refs], ['Z'])

    def test_command_line_overrides_the_publication_module_setting(self):
        pm = 'PMC-MODEL-C3002-EPWG1-00_001-00_en-US.xml'
        files = {name(): module(), pm: f'<pm><content><pmEntry>{ref()}</pmEntry></content></pm>'}
        for setting in (True, False):
            with self.subTest(setting=setting):
                option = '--no-update-pm-references' if setting else '--update-pm-references'
                self.assert_ok(self.run_files(files, {'update_pm_references': setting}, option))
                category = '01_unchanged' if setting else '02_changed_reference'
                self.assertTrue((self.out / category / pm).exists())

    def test_line_endings_and_trailing_nodes_are_kept(self):
        data = (module(ref(), info='300') + '\n<!-- end -->').replace('\n', '\r\n').encode('utf-8')
        self.assert_ok(self.run_files({name(): module(), name(info='300'): data}))
        raw = (self.out / '02_changed_reference' / name(info='300')).read_bytes()
        self.assertTrue(raw.endswith(b'</dmodule>\r\n<!-- end -->'))
        self.assertEqual(raw.count(b'\n'), raw.count(b'\r\n'))


class ConfigurationTests(Base):
    def test_invalid_configuration_stops_the_run(self):
        for bad in ({'typo': 1}, {'use_config_info_code': 'true'}, {'container_issue_month': '13'},
                    {'container_issue_number': '1'}, {'container_default_dcv': '../'}, {'max_workers': 0},
                    {'on_group_conflict': 'ignore'}, {'preserve_status_elements': ['applic']}):
            with self.subTest(bad):
                result = self.run_files({name(): module()}, bad)
                self.assertEqual(result.returncode, 1)
                self.assertIn('Configuration error', result.stdout)
                self.assertFalse(self.out.exists())

    def test_shipped_configuration_and_schema_match_the_script(self):
        root = SCRIPT.parent
        schema = app.json.loads((root / 'container_config.schema.json').read_text(encoding='utf-8'))
        self.assertEqual(set(schema['properties']) - {'$schema'}, set(app.ScriptConfig._DEFAULTS))
        app.ScriptConfig.load_from_file(root / 'container_config.json')

    def test_worker_processes_give_the_same_result(self):
        for i in range(320):
            asy = f'{i:04}'
            (self.source / name().replace('5678', asy)).write_text(
                module(ref()).replace('assyCode="5678"', f'assyCode="{asy}"'), encoding='utf-8')
        self.assert_ok(self.run_files({}, {'max_workers': 1}))
        single = self.snapshot()
        entry = subprocess.run([sys.executable, str(SCRIPT.with_name('containerize.py')), str(self.source), str(self.out),
                                '--config', str(self.root / 'config.json'), '--logs_dir', str(self.root / 'logs')],
                               capture_output=True, text=True)
        self.assert_ok(entry)
        self.assert_ok(self.run_files({}, {'max_workers': 2}))
        self.assertEqual(self.snapshot(), single)
        self.assertEqual(len(single), 640)


if __name__ == '__main__':
    unittest.main()
