"""Offline tests for lab/assert-pqc.py (S77, S78, S79, D13). Synthetic results only."""
import copy
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LAB_CERTS = ('LabTdeCert', 'LabBackupCert', 'LabSafeCert', 'LabUnusedCert')


def load():
    spec = importlib.util.spec_from_file_location('assert_pqc', ROOT / 'lab/assert-pqc.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def good():
    server = {
        'S77': {'rows': [['16', 'unknown', 'NOT POSSIBLE: SQL Server 2022 on Linux has no TLS 1.3']]},
        'S78': {'rows': [['0x74000004', 'TRUE', 'TCP', '1']]},
        'S79': {'rows': [['certificate', n, 'not shown by the catalog', '2048'] for n in LAB_CERTS]},
    }
    dbs = ['DemoShop', 'CertTde', 'CertBak', 'Other']
    return {'dbs': dbs, 'results': {'server': server, 'db': {d: {'D13': {'rows': []}} for d in dbs}}}


def run(data):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / 'results.json'
        path.write_text(data if isinstance(data, str) else json.dumps(data))
        return load().main(str(path))


class AssertPqcTests(unittest.TestCase):
    def test_the_expected_lab_result_passes(self):
        self.assertEqual(run(good()), 0)

    def test_each_wrong_result_fails(self):
        def s(cid, value):
            return lambda d: d['results']['server'].__setitem__(cid, value)

        unknown = {'rows': [['16', 'unknown', 'UNKNOWN: edition or version not assessed']]}
        certs = good()['results']['server']['S79']['rows']
        changes = [
            s('S77', unknown), s('S77', {'rows': []}), s('S77', {'error': 'x'}),
            s('S78', {'rows': []}), s('S78', {'error': 'x'}),
            s('S78', {'rows': [['NULL', 'TRUE', 'TCP', '1']]}),
            s('S78', {'rows': [['0x74000004', 'FALSE', 'TCP', '1']]}),
            s('S78', {'rows': [['0x74000004', 'TRUE', 'TCP', '0']]}),
            s('S79', {'rows': certs[1:]}), s('S79', {'error': 'x'}),
            s('S79', {'rows': certs + [['certificate', '##MS_X##', 'not shown by the catalog', '2048']]}),
            s('S79', {'rows': certs + [['certificate', 'Extra', 'RSA_2048', '2048']]}),
            lambda d: d['results']['db']['DemoShop']['D13'].update(rows=[['certificate', 'x', 'y', '1']]),
            lambda d: d['results']['db'].__setitem__('Other', {'D13': {'error': 'x'}}),
            lambda d: d['results']['db'].__setitem__('Other', {}),
            lambda d: d['results']['db'].pop('CertTde'),
            lambda d: d.__setitem__('dbs', []),
        ]
        for i, change in enumerate(changes):
            data = copy.deepcopy(good())
            change(data)
            with self.subTest(i=i):
                self.assertEqual(run(data), 1)

    def test_unreadable_input_fails(self):
        for text in ('', '[]', '{}', '{"dbs": [], "dbs": []}', '{"results": NaN}'):
            with self.subTest(text=text):
                self.assertEqual(run(text), 1)


if __name__ == '__main__':
    unittest.main()
