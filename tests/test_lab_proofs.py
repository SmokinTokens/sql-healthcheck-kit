"""Proof-hash freshness, offline. Synthetic results only: no SQL Server ran here."""
import copy
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from sqlhc import lab_proofs
from sqlhc.checks import SERVER_CHECKS, DB_CHECKS

ROOT = Path(__file__).resolve().parents[1]
PASSED = sorted(set(filter(None, lab_proofs.REGISTRY.values())))


def raw():
    return {'dbs': ['Demo', 'demo'], 'results': {
        'server': {c['id']: {'rows': []} for c in SERVER_CHECKS},
        'db': {db: {c['id']: {'rows': []} for c in DB_CHECKS} for db in ('Demo', 'demo')}}}


def copy_sources(tmp):
    root = Path(tmp)
    for name in set(lab_proofs.COMMON) | set(PASSED):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes((ROOT / name).read_bytes())
    return root


class RegistryTests(unittest.TestCase):
    def test_registry_matches_catalog_and_driver(self):
        self.assertEqual(set(lab_proofs.REGISTRY), {c['id'] for c in SERVER_CHECKS + DB_CHECKS})
        driver = (ROOT / 'lab/run-lab.sh').read_text()
        seeds = {'lab/' + s for s in re.findall(r'as_sa "\$HERE/(seed-[a-z0-9-]+\.sql)"', driver)}
        self.assertTrue(seeds)
        self.assertEqual(seeds, {n for n in lab_proofs.COMMON if n.startswith('lab/seed-')})
        asserts = {'lab/' + a for a in re.findall(r'python3 "\$HERE/(assert-[a-z0-9-]+\.py)"', driver)}
        self.assertEqual(asserts, set(PASSED))

    def test_driver_records_success_only_after_each_assertion(self):
        driver = (ROOT / 'lab/run-lab.sh').read_text()
        lines = driver.splitlines()
        self.assertLess(driver.index('sqlhc.lab_proofs snapshot'), driver.index('$DOCKER run'))
        self.assertIn('python3 -m sqlhc.lab_proofs finalize', driver)
        for name in PASSED:
            marker = 'PASSED_ASSERTIONS+=("' + name + '")'
            self.assertIn(marker, lines)
            self.assertTrue(lines[lines.index(marker) - 1].startswith(
                'python3 "$HERE/' + Path(name).name + '" "$OUT/results.json"'))


class FreshnessTests(unittest.TestCase):
    def test_sample_proofs_are_fresh(self):
        """The gate: any proof recorded in the sample must match today's files."""
        data = json.loads((ROOT / 'docs/sample-results.json').read_text())
        lab_proofs.verify_sample(data, ROOT)

    def test_sample_proofs_come_from_the_first_lead_lab_run(self):
        # Lead lab run 2026-12-07 (proof 48): only checks whose sample result equals the raw
        # lab result carry a proof; redacted or trimmed display results stay unproven.
        data = json.loads((ROOT / 'docs/sample-results.json').read_text())
        unproven = lab_proofs.verify_sample(data, ROOT)
        self.assertEqual(len(data['lab_proofs']), 40)
        for cid in ('S65', 'S66', 'S67', 'S68', 'S69', 'S70', 'S71', 'S72', 'S73', 'S74', 'S76', 'S64',
                    'S77', 'S78', 'S79'):
            self.assertNotIn(cid, unproven)
        for cid in ('D07', 'S22', 'S53'):
            self.assertIn(cid, unproven)

    def test_lab_run_round_trip_then_each_change_goes_stale(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = copy_sources(tmp)
            bound = lab_proofs.finalize(lab_proofs.snapshot(root), raw(), root, PASSED)
            self.assertEqual(set(bound['lab_proofs']),
                             {c for c, a in lab_proofs.REGISTRY.items() if a})
            unproven = lab_proofs.verify_sample(bound, root)
            self.assertIn('S01', unproven)
            self.assertNotIn('S65', unproven)
            for name in ('lab/seed-bpt.sql', 'lab/assert-bpt.py', 'sqlhc/checks.py'):
                saved = (root / name).read_bytes()
                (root / name).write_bytes(saved + b'\n-- edit\n')
                with self.subTest(name=name), self.assertRaisesRegex(ValueError, 'stale'):
                    lab_proofs.verify_sample(bound, root)
                (root / name).write_bytes(saved)
            changed = copy.deepcopy(bound)
            changed['results']['server']['S65']['rows'] = [['x'] * len(lab_proofs.CHECKS['S65']['cols'])]
            with self.assertRaisesRegex(ValueError, 'stale'):
                lab_proofs.verify_sample(changed, root)

    def test_changed_check_sql_goes_stale(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = copy_sources(tmp)
            bound = lab_proofs.finalize(lab_proofs.snapshot(root), raw(), root, PASSED)
            check = lab_proofs.CHECKS['S65']
            saved = check['sql']
            try:
                check['sql'] = saved + ' '
                with self.assertRaisesRegex(ValueError, 'stale'):
                    lab_proofs.verify_sample(bound, root)
            finally:
                check['sql'] = saved

    def test_only_a_fully_passed_unchanged_run_gets_hashes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = copy_sources(tmp)
            before = lab_proofs.snapshot(root)
            for passed in ([], PASSED[1:], PASSED + ['lab/other.py'], PASSED + PASSED[:1], None):
                with self.subTest(passed=passed), self.assertRaises(ValueError):
                    lab_proofs.finalize(before, raw(), root, passed)
            for cid in ('S01', 'S65'):
                bad = raw()
                bad['results']['server'][cid] = {'error': 'not run'}
                with self.subTest(cid=cid), self.assertRaises(ValueError):
                    lab_proofs.finalize(before, bad, root, PASSED)
            (root / 'lab/seed-bpt.sql').write_bytes(b'-- edited mid-run\n')
            with self.assertRaisesRegex(ValueError, 'changed'):
                lab_proofs.finalize(before, raw(), root, PASSED)

    def test_a_source_outside_the_root_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            root = base / 'kit'
            copy_sources(root)
            source = root / 'lab/seed-bpt.sql'
            before = lab_proofs.bind('S65', {'rows': []}, root)
            # The second folder shares the first letters of the root, so a text comparison would accept it.
            for place, ok in (('kit/other.sql', True), ('other.sql', False), ('kit-2/other.sql', False)):
                target = base / place
                target.parent.mkdir(exist_ok=True)
                target.write_bytes((ROOT / 'lab/seed-bpt.sql').read_bytes())
                source.unlink()
                source.symlink_to(target)
                with self.subTest(place=place):
                    if ok:
                        self.assertEqual(lab_proofs.bind('S65', {'rows': []}, root), before)
                    else:
                        with self.assertRaisesRegex(ValueError, 'outside root'):
                            lab_proofs.bind('S65', {'rows': []}, root)
            for target in (root, root / 'lab'):
                source.unlink()
                source.symlink_to(target)
                with self.subTest(target=target.name), self.assertRaisesRegex(ValueError, 'not a file'):
                    lab_proofs.bind('S65', {'rows': []}, root)

    def test_bad_proof_maps_refused(self):
        for proofs in ([], {'S999': {}}, {'S01': {}}, {'S65': {}}):
            data = raw()
            data['lab_proofs'] = proofs
            with self.subTest(proofs=proofs), self.assertRaises(ValueError):
                lab_proofs.verify_sample(data, ROOT)

    def test_cli_does_not_overwrite_and_rejects_duplicate_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            snap, rawf, out = base / 's.json', base / 'r.json', base / 'o.json'
            rawf.write_text(json.dumps(raw()))

            def run(*args):
                return subprocess.run([sys.executable, '-m', 'sqlhc.lab_proofs', *map(str, args)],
                                      cwd=ROOT, capture_output=True, text=True, timeout=30)
            self.assertEqual(run('snapshot', snap).returncode, 0)
            self.assertEqual(run('finalize', snap, rawf, out, *PASSED).returncode, 0)
            saved = out.read_bytes()
            self.assertNotEqual(run('finalize', snap, rawf, out, *PASSED).returncode, 0)
            self.assertEqual(out.read_bytes(), saved)
            rawf.write_text('{"dbs": [], "dbs": []}')
            self.assertNotEqual(run('finalize', snap, rawf, base / 'o2.json', *PASSED).returncode, 0)
            self.assertFalse((base / 'o2.json').exists())


if __name__ == '__main__':
    unittest.main()
