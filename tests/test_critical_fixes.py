"""Regression tests for the five critical defects fixed in v2.2.8."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'S1000DContainerizationScript_v2-2-6.py'
spec = importlib.util.spec_from_file_location('container_script_critical', SCRIPT)
app = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = app
spec.loader.exec_module(app)

XLINK = 'xmlns:xlink="http://www.w3.org/1999/xlink"'
HREF = '{http://www.w3.org/1999/xlink}href'


def name(sdc='A', dcv='A', info='123', issue='001', learn=''):
    return f'DMC-MODEL-{sdc}-12-34-5678-00{dcv}-{info}A-A{learn}_{issue}-00_en-US.xml'


def code(sdc='A', dcv='A', info='123', extra=''):
    return (f'<dmCode modelIdentCode="MODEL" systemDiffCode="{sdc}" systemCode="12" subSystemCode="3" '
            f'subSubSystemCode="4" assyCode="5678" disassyCode="00" disassyCodeVariant="{dcv}" '
            f'infoCode="{info}" infoCodeVariant="A" itemLocationCode="A"{extra}/>')


def ref(href=None, issue=None, **kwargs):
    link = f' {XLINK} xlink:href="{href}"' if href else ''
    info = f'<issueInfo issueNumber="{issue}" inWork="00"/>' if issue else ''
    return f'<dmRef{link}><dmRefIdent>{code(**kwargs)}{info}</dmRefIdent></dmRef>'


def assertion(value):
    return f'<assert applicPropertyIdent="model" applicPropertyType="prodattr" applicPropertyValues="{value}"/>'


def module(content='', applic='<applic><displayText><simplePara>All</simplePara></displayText></applic>',
           title='Pump', encoding='UTF-8', doctype='', **kwargs):
    return (f'<?xml version="1.0" encoding="{encoding}"?>\n{doctype}<dmodule><identAndStatusSection><dmAddress>'
            f'<dmIdent>{code(**kwargs)}<language languageIsoCode="en" countryIsoCode="US"/>'
            f'<issueInfo issueNumber="001" inWork="00"/></dmIdent><dmAddressItems><dmTitle><techName>{title}'
            f'</techName></dmTitle></dmAddressItems></dmAddress><dmStatus>{applic}</dmStatus>'
            f'</identAndStatusSection><content>{content}</content></dmodule>')


def repository(value, *entries):
    applics = ''.join(f'<applic id="app-{i}">{logic}</applic>' for i, (_, logic) in enumerate(entries))
    specs = ''.join(f'<applicSpec applicMapRefId="app-{i}"><applicSpecIdent applicIdentValue="{ident}"/></applicSpec>'
                    for i, (ident, _) in enumerate(entries))
    return module(f'<referencedApplicGroup>{applics}</referencedApplicGroup><commonRepository><applicRepository>'
                  f'{specs}</applicRepository></commonRepository>', info=value)


class CriticalFixTests(unittest.TestCase):
    def setUp(self):
        app.config = app.ScriptConfig()
        self.temp = tempfile.TemporaryDirectory(prefix='critical-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / 'input'
        self.source.mkdir()
        self.out = self.root / 'out'

    def run_files(self, files, config=None, *args):
        for filename, data in files.items():
            (self.source / filename).write_bytes(data if isinstance(data, bytes) else data.encode('utf-8'))
        cfg = self.root / 'config.json'
        cfg.write_text(json.dumps(config or {}), encoding='utf-8')
        return subprocess.run([sys.executable, str(SCRIPT), str(self.source), str(self.out), '--config', str(cfg),
                               '--logs_dir', str(self.root / 'logs'), *args],
                              capture_output=True, text=True, encoding='utf-8')

    def problems(self):
        report = (self.root / 'logs' / 'validation_report.html').read_text(encoding='utf-8')
        data = report.split('const issues = ', 1)[1].split(';\n', 1)[0]
        return {(i['severity'], i['problem_type']) for i in json.loads(data) if i['severity'] != 'OK'}

    def published(self, category, filename):
        return app.etree.parse(str(self.out / category / filename)).getroot()

    def container_applic(self, info='123'):
        return self.published('04_new_container', name('A000', 'Z', info)).find('.//dmStatus/applic')

    # K1: encodings
    def test_encodings_are_read_and_rewritten_as_utf8(self):
        content = ref(dcv='B')
        variants = {
            'bom': b'\xef\xbb\xbf' + module(content, title='Tür', info='300').encode('utf-8'),
            'utf16': module(content, title='Tür', info='300', encoding='UTF-16').encode('utf-16'),
            'latin1': module(content, title='Tür', info='300', encoding='ISO-8859-1').encode('iso-8859-1'),
            'charref': module(content, title='T&#252;r', info='300', encoding='ISO-8859-1').encode('ascii'),
        }
        for label, data in variants.items():
            with self.subTest(label):
                result = self.run_files({name(): module(), name(dcv='B'): module(dcv='B'), name(info='300'): data})
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                for category, filename in (('02_changed_reference', name(info='300')),
                                           ('04_new_container', name('A000', 'Z', '300'))):
                    self.assertEqual(self.published(category, filename).findtext('.//techName'), 'Tür')

    def test_prolog_with_markup_characters_in_literals_is_preserved(self):
        doctype = ('<!DOCTYPE dmodule PUBLIC "-//X//ab//EN" "x>y.dtd" [\n<!-- ]> \' -->\n'
                   '<!ENTITY fig SYSTEM "a]b>.cgm" NDATA cgm>\n<!NOTATION cgm SYSTEM "cgm">]>\n<!-- note -->\n')
        path = self.source / name()
        path.write_bytes(module(doctype=doctype).encode('utf-8'))
        header, tree = app.read_xml_file(path)
        self.assertEqual(header, '<?xml version="1.0" encoding="UTF-8"?>\n' + doctype)
        self.assertEqual(tree.tag, 'dmodule')

    def test_system_ids_that_are_no_valid_uris_are_accepted_and_preserved(self):
        for number, sysid in enumerate(('a b.cgm', 'fig#1.cgm', 'D:\\figs\\Tür 100%.cgm', "it's.cgm")):
            for encoding in ('UTF-8', 'ISO-8859-1', 'UTF-16'):
                with self.subTest(sysid=sysid, encoding=encoding):
                    doctype = ('<!DOCTYPE dmodule [\n<!-- SYSTEM "x y" -->\n<!NOTATION cgm PUBLIC "-//A B//EN" "c d">\n'
                               f'<!ENTITY fig SYSTEM "{sysid}" NDATA cgm>\n<!ENTITY t "SYSTEM \'a b\'">]>\n')
                    path = self.root / f'{number}_{encoding}.xml'
                    path.write_bytes(module(title='Tür', doctype=doctype, encoding=encoding).encode(encoding))
                    header, tree = app.read_xml_file(path)
                    self.assertEqual(header, '<?xml version="1.0" encoding="UTF-8"?>\n' + doctype)
                    self.assertEqual(tree.findtext('.//techName'), 'Tür')

    # K2: broken links
    def test_link_missing_from_input_is_a_warning_and_output_is_published(self):
        result = self.run_files({name(): module(ref(info='999'))})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.problems(), {('WARNING', 'PREEXISTING_BROKEN_LINK')})
        self.assertIn('Published 2 files', result.stdout)

    def test_input_validation_still_reports_broken_links_as_errors(self):
        result = self.run_files({name(): module(ref(info='999'))}, None, '--validate-input')
        self.assertEqual(result.returncode, 1)
        self.assertEqual(self.problems(), {('ERROR', 'BROKEN_LINK')})

    def test_target_lost_by_the_run_is_an_error(self):
        source = self.source / name()
        source.write_text(module(ref(info='300')), encoding='utf-8')
        target = self.source / name(info='300')
        issues = app.run_validation([source], {}, [source, target])
        self.assertEqual([(i.severity, i.problem_type) for i in issues], [('ERROR', 'BROKEN_LINK')])

    def test_missing_generated_container_is_an_error(self):
        source = self.source / name()
        source.write_text(module(ref(sdc='A000', dcv='Z', info='300')), encoding='utf-8')
        container = app.parse_dmc_from_filename(name('A000', 'Z', '300'))
        issues = app.run_validation([source], {container.get_module_key(): container}, [source])
        self.assertEqual([(i.severity, i.problem_type) for i in issues], [('ERROR', 'BROKEN_LINK')])

    # K3: xlink:href
    def test_href_follows_the_retargeted_code(self):
        urn = 'URN:S1000D:DMC-MODEL-A-12-34-5678-00A-123A-A'
        new = 'URN:S1000D:DMC-MODEL-A000-12-34-5678-00Z-123A-A'
        learn = ' learnCode="H31" learnEventCode="A"'
        content = (ref(urn) + ref(urn + '_007-00') + ref(urn + '-H31A_002-00', extra=learn)
                   + ref('#local'))
        result = self.run_files({name(): module(), name(learn='-H31A'): module(extra=learn),
                                 name(info='300'): module(content, info='300')})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        refs = self.published('02_changed_reference', name(info='300')).findall('.//content/dmRef')
        self.assertEqual([r.get(HREF) for r in refs],
                         [new, new + '_001-00', new + '_001-00', '#local'])
        self.assertEqual(self.problems(), set())

    def test_href_mismatch_is_reported(self):
        path = self.source / name()
        path.write_text(module(ref('URN:S1000D:DMC-MODEL-A-12-34-5678-00A-999A-A')), encoding='utf-8')
        self.assertIn('HREF_MISMATCH', [i.problem_type for i in app.run_validation([path], {})])

    # K4: modules using the container variant
    def test_regular_module_with_variant_z_is_kept_and_grouped(self):
        real = name('B', 'Z')
        result = self.run_files({name(): module(), real: module('<para>keep</para>', sdc='B', dcv='Z')})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.published('01_unchanged', real).findtext('.//para'), 'keep')
        members = self.published('04_new_container', name('A000', 'Z')).findall('.//container/refs/dmRef')
        self.assertEqual(len(members), 2)

    def test_existing_container_is_still_regenerated(self):
        old = name('A000', 'Z', issue='004')
        result = self.run_files({name(): module(), old: module(f'<container><refs>{ref()}</refs></container>',
                                                              sdc='A000', dcv='Z')})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual({p.name for p in self.out.rglob('*.xml')}, {name(), name('A000', 'Z', issue='005')})

    def test_regular_module_with_container_code_stops_the_run(self):
        result = self.run_files({name(): module(), name('A000', 'Z'): module('<para/>', sdc='A000', dcv='Z')})
        self.assertEqual(result.returncode, 1)
        self.assertIn('has the code of the container', result.stdout)
        self.assertFalse(self.out.exists())

    # K5: applicRef
    def test_applic_ref_is_resolved_and_merged(self):
        result = self.run_files({
            name('A', 'A', '0A2'): repository('0A2', ('id-1', assertion('X'))),
            name(): module(applic='<applicRef applicIdentValue="id-1"/>'),
            name(dcv='B'): module(applic=f'<applic>{assertion("Y")}</applic>', dcv='B')})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual([a.get('applicPropertyValues') for a in self.container_applic().iter('assert')], ['X', 'Y'])
        self.assertEqual(self.container_applic().findtext('.//simplePara'), 'model: X or model: Y')

    def test_newest_repository_issue_wins(self):
        result = self.run_files({
            name(info='0A2', issue='001'): repository('0A2', ('id-1', assertion('OLD'))),
            name(info='0A2', issue='002'): repository('0A2', ('id-1', assertion('NEW'))),
            name(): module(applic='<applicRef applicIdentValue="id-1"/>')})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.container_applic().find('assert').get('applicPropertyValues'), 'NEW')

    def test_unresolved_or_ambiguous_applic_ref_stops_the_run(self):
        user = {name(): module(applic='<applicRef applicIdentValue="id-1"/>')}
        cases = {
            'missing': {},
            'ambiguous': {name(info='0A2'): repository('0A2', ('id-1', assertion('X')), ('id-1', assertion('Y')))},
            'text only': {name(info='0A2'): repository('0A2', ('id-1', '<displayText/>'))},
        }
        for label, files in cases.items():
            with self.subTest(label):
                result = self.run_files({**user, **files})
                self.assertEqual(result.returncode, 1)
                self.assertIn("applicRef 'id-1'", result.stdout)
                self.assertEqual(list(self.out.rglob('*.xml')), [])


if __name__ == '__main__':
    unittest.main()
