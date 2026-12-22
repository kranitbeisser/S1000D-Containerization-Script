import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1] / 'S1000DContainerizationScript_v2-2-6.py'
spec = importlib.util.spec_from_file_location('container_script', SCRIPT)
app = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = app
spec.loader.exec_module(app)

NAME = 'DMC-MODEL-A001-12-34-5678-00A-123A-A_001-00_en-US.xml'


def module_xml(content='', info='123'):
    return f'''<dmodule><identAndStatusSection><dmAddress><dmIdent>
    <dmCode modelIdentCode="MODEL" systemDiffCode="A001" systemCode="12"
    subSystemCode="3" subSubSystemCode="4" assyCode="5678" disassyCode="00"
    disassyCodeVariant="A" infoCode="{info}" infoCodeVariant="A" itemLocationCode="A"/>
    <language languageIsoCode="en" countryIsoCode="US"/>
    <issueInfo issueNumber="001" inWork="00"/></dmIdent></dmAddress>
    <dmStatus><applic><displayText><simplePara>All</simplePara></displayText></applic>
    </dmStatus></identAndStatusSection><content>{content}</content></dmodule>'''


def reference(language='en', info='123'):
    tree = app.etree.fromstring(module_xml(info=info))
    ident = tree.find('.//dmIdent')
    ident.tag = 'dmRefIdent'
    ident.remove(ident.find('issueInfo'))
    ident.find('language').set('languageIsoCode', language)
    return '<dmRef>' + app.etree.tostring(ident, encoding='unicode') + '</dmRef>'


class RegressionTests(unittest.TestCase):
    def setUp(self):
        app.config = app.ScriptConfig()
        self.temp = tempfile.TemporaryDirectory(prefix='test-run-', dir=SCRIPT.parent)
        self.addCleanup(self.cleanup_temp)
        self.root = Path(self.temp.name)

    def cleanup_temp(self):
        assert self.root.resolve().parent == SCRIPT.parent.resolve()
        assert self.root.name.startswith('test-run-')
        self.temp.cleanup()

    def run_cli(self, source, output, *args):
        cfg = self.root / 'config.json'
        cfg.write_text('{}', encoding='utf-8')
        return subprocess.run([sys.executable, str(SCRIPT), str(source), str(output),
                               '--config', str(cfg), '--logs_dir', str(self.root / 'logs'), *args],
                              capture_output=True, text=True)

    def test_reject_output_ancestor_without_deleting_input(self):
        source = self.root / '01_unchanged'
        source.mkdir()
        path = source / NAME
        path.write_text(module_xml(), encoding='utf-8')
        result = self.run_cli(source, self.root)
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(path.exists())

    def test_duplicate_names_fail_before_output_cleanup(self):
        source = self.root / 'input'
        for sub in ('one', 'two'):
            (source / sub).mkdir(parents=True)
            (source / sub / NAME).write_text(module_xml(), encoding='utf-8')
        output = self.root / 'out'
        (output / '01_unchanged').mkdir(parents=True)
        sentinel = output / '01_unchanged' / 'old.xml'
        sentinel.write_text('<old/>', encoding='utf-8')
        result = self.run_cli(source, output)
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(sentinel.exists())

    def test_invalid_input_fails_before_cleanup(self):
        source = self.root / 'input'
        source.mkdir()
        (source / NAME).write_text('<broken>', encoding='utf-8')
        output = self.root / 'out'
        (output / '01_unchanged').mkdir(parents=True)
        sentinel = output / '01_unchanged' / 'old.xml'
        sentinel.write_text('<old/>', encoding='utf-8')
        result = self.run_cli(source, output)
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(sentinel.exists())

    def test_validation_errors_have_nonzero_exit(self):
        source = self.root / 'input'
        source.mkdir()
        (source / NAME).write_text('<broken>', encoding='utf-8')
        result = self.run_cli(source, self.root / 'out', '--validate-input')
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue((self.root / 'logs' / 'validation_report.html').exists())
        self.assertFalse((self.root / 'out').exists())

    def test_wrong_language_is_broken_link(self):
        source = self.root / NAME
        source.write_text(module_xml(reference('de')), encoding='utf-8')
        issues = app.run_validation([source], {})
        self.assertIn('BROKEN_LINK', [i.problem_type for i in issues])

    def test_excluded_reference_not_retargeted_when_info_codes_collapsed(self):
        app.config = app.ScriptConfig({'use_config_info_code': True})
        source = self.root / NAME
        source.write_text(module_xml(reference(info='000')), encoding='utf-8')
        dmc = app.parse_dmc_from_filename(NAME)
        container = app.parse_dmc_from_filename(NAME.replace('A001', 'A000').replace('00A-', '00Z-').replace('123A-', '914A-'))
        dirs = {key: self.root / key for key in ('unchanged', 'changed')}
        for path in dirs.values():
            path.mkdir()
        app.update_dm_references(source, {dmc.get_module_key(): container}, dirs)
        tree = app.etree.parse(str(dirs['changed'] / NAME))
        self.assertEqual(tree.find('.//content/dmRef/dmRefIdent/dmCode').get('infoCode'), '000')

    def test_write_failure_propagates(self):
        with patch.object(Path, 'open', side_effect=OSError('disk full')):
            with self.assertRaises(OSError):
                app.write_xml_file(app.etree.Element('dmodule'), '', self.root / 'result.xml')

    def test_validator_exception_is_reported(self):
        with patch.object(app, 'validate_single_dm', side_effect=RuntimeError('failure')):
            issues = app.run_validation([self.root / NAME], {})
        self.assertEqual(issues[0].problem_type, 'VALIDATION_ERROR')

    def test_report_data_cannot_close_script_element(self):
        payload = '</script><script>alert(1)</script>'
        app.generate_html_report([app.ValidationIssue(payload, 1, 'ERROR', 'TEST', payload)], self.root, 1)
        report = (self.root / 'validation_report.html').read_text(encoding='utf-8')
        self.assertNotIn(payload, report)
        data = report.split('const issues = ', 1)[1].split(';', 1)[0]
        self.assertEqual(json.loads(data)[0]['details'], payload)

    def test_filename_must_match_completely(self):
        self.assertIsNone(app.parse_dmc_from_filename(NAME + '.bak'))

    def test_successful_generation(self):
        source = self.root / 'input'
        source.mkdir()
        (source / NAME).write_text(module_xml(), encoding='utf-8')
        result = self.run_cli(source, self.root / 'out')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(len(list((self.root / 'out' / '04_new_container').glob('*.xml'))), 1)
        self.assertTrue((self.root / 'out' / '01_unchanged' / NAME).exists())

    def test_generation_failure_stops_reference_updates(self):
        source = self.root / 'input'
        source.mkdir()
        (source / NAME).write_text(module_xml(), encoding='utf-8')
        argv = [str(SCRIPT), str(source), str(self.root / 'out')]
        with patch.object(sys, 'argv', argv), patch.object(app, 'setup_logging'), \
                patch.object(app.ScriptConfig, 'load_from_file', return_value=app.ScriptConfig()), \
                patch.object(app, 'create_container_dm', side_effect=OSError('disk full')), \
                patch.object(app, 'update_dm_references') as update:
            with self.assertRaises(SystemExit) as stopped:
                app.main()
            self.assertEqual(stopped.exception.code, 1)
            update.assert_not_called()

    def test_container_preserves_restrictions_and_verification(self):
        source = self.root / NAME
        restrictions = '<dataRestrictions><restrictionInstructions><dataDistribution>Restricted distribution</dataDistribution></restrictionInstructions></dataRestrictions>'
        qa = '<qualityAssurance><firstVerification verificationType="onobject"/></qualityAssurance>'
        source.write_text(module_xml().replace('<dmStatus>', '<dmStatus>' + restrictions + qa), encoding='utf-8')
        dmc = app.parse_dmc_from_filename(NAME)
        container_dmc = app.make_container_dmc([app.scan_module(source)], None)
        plan = app.plan_container([app.scan_module(source)], container_dmc, app.ApplicabilityIndex())
        app.create_container_dm(plan, self.root / 'out')
        tree = app.etree.parse(str(self.root / 'out' / dmc.to_filename(True)))
        self.assertEqual(tree.findtext('.//dataDistribution'), 'Restricted distribution')
        self.assertEqual(tree.find('.//firstVerification').get('verificationType'), 'onobject')
        self.assertIsNone(tree.find('.//exportControl'))

    def test_staging_failure_preserves_previous_output(self):
        destination = self.root / 'out' / '01_unchanged'
        destination.mkdir(parents=True)
        (destination / 'old.xml').write_bytes(b'previous')
        with self.assertRaises(RuntimeError):
            with app.staged_output({'unchanged': destination}) as staged:
                (staged['unchanged'] / 'new.xml').write_bytes(b'new')
                raise RuntimeError('validation failed')
        self.assertEqual((destination / 'old.xml').read_bytes(), b'previous')
        self.assertEqual(list(destination.parent.iterdir()), [destination])

    def test_publish_rename_failure_rolls_back(self):
        destinations = {str(i): self.root / 'out' / str(i) for i in range(3)}
        for path in destinations.values():
            path.mkdir(parents=True)
            (path / 'old.xml').write_bytes(b'previous')
        original = Path.rename
        def rename(path, target):
            if path.parent.name.startswith('.staging_') and path.name == '1':
                raise OSError('injected publication failure')
            return original(path, target)
        with self.assertRaises(OSError):
            with patch.object(Path, 'rename', rename):
                with app.staged_output(destinations) as staged:
                    for path in staged.values():
                        (path / 'new.xml').write_bytes(b'new')
        for path in destinations.values():
            self.assertEqual((path / 'old.xml').read_bytes(), b'previous')
            self.assertFalse((path / 'new.xml').exists())


if __name__ == '__main__':
    unittest.main()
