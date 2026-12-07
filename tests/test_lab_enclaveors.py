"""Offline tests for lab proof 49 (S75); no live SQL Server run is claimed."""
import importlib.util
import itertools
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_s75_enclaveors import ENCLAVE, ORS, ROOT, run  # noqa: E402

ROOT = Path(ROOT)
ASSERT = ROOT / 'lab/assert-enclaveors.py'
SEED = ROOT / 'lab/seed-enclaveors.sql'


def module():
    spec = importlib.util.spec_from_file_location('assert_enclaveors', ASSERT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def sa(ors_dyn=1, enclave=None):
    """The planted fixture as sa would read it: openrowset 0 configured, 0 in use when dynamic."""
    iu = 0 if ors_dyn == 1 else 1
    items = []
    if enclave is not None:
        items.append(f'O|{ENCLAVE}|{enclave[0]}|{enclave[1]}|0|0|2;')
    items.append(f'O|{ORS}|{iu}|0|{ors_dyn}|0|1;')
    return ''.join(items) + 'E;'


class AssertTests(unittest.TestCase):
    def setUp(self):
        self.mod = module()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def invoke(self, text=None, rows=None, raw=None):
        text = sa() if text is None else text
        path = Path(self.tmp.name) / 'results.json'
        if raw is None:
            parsed = self.mod.parse_sa(text) or self.mod.parse_sa(sa())
            raw = json.dumps({'results': {'server': {'S75': {'rows': self.mod.predict(parsed)}
                                                     if rows is None else rows}}})
        path.write_text(raw)
        return subprocess.run([sys.executable, '-I', str(ASSERT), str(path), text], capture_output=True, text=True)

    def test_cols_match_the_check(self):
        from sqlhc.checks import SERVER_CHECKS
        s75 = next(c for c in SERVER_CHECKS if c['id'] == 'S75')
        self.assertEqual(self.mod.COLS, s75['cols'])
        self.assertEqual(self.mod.UNKNOWN_ROW, run(skip=(ORS,))[0])

    def test_prediction_matches_shipped_sql_all_branches(self):
        for ei, ec, oi, oc, ed, od in itertools.product((0, 1, 2), (0, 1, 2), (0, 1), (0, 1), (0, 1), (0, 1)):
            opts = {ENCLAVE: (ei, ec, ed, 0, 2), ORS: (oi, oc, od, 0, 1)}
            self.assertEqual(self.mod.predict(opts),
                             run(enclave=(ei, ec), ors=(oi, oc), enclave_dyn=ed, ors_dyn=od), opts)
        opts = {ORS: (0, 0, 1, 0, 1)}
        self.assertEqual(self.mod.predict(opts), run(ors=(0, 0), skip=(ENCLAVE,)))
        opts = {ENCLAVE: (1, 1, 0, 0, 2)}
        self.assertEqual(self.mod.predict(opts), run(enclave=(1, 1), skip=(ORS,)))
        for value in (2, 5, 2147483647):
            opts = {ORS: (value, value, 1, 0, value)}
            self.assertEqual(self.mod.predict(opts), run(ors=(value, value), ors_range=(0, value), skip=(ENCLAVE,)))
        # Out of the row's own range: unknown, both sides.
        opts = {ENCLAVE: (3, 3, 0, 0, 2), ORS: (1, 1, 1, 0, 1)}
        self.assertEqual(self.mod.predict(opts), run(enclave=(3, 3)))

    def test_gate_accepts_both_fixture_shapes_and_compares_every_column(self):
        for text in (sa(1), sa(0), sa(1, (0, 0)), sa(0, (0, 0))):
            p = self.invoke(text)
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
            self.assertTrue(p.stdout.startswith('proof: hc_reader ran S75'))
            self.assertIn('offline only', p.stdout)
            rows = self.mod.predict(self.mod.parse_sa(text))
            self.assertEqual([r[0] for r in rows], [ORS])
            for i in range(self.mod.WIDTH):
                mutated = [r[:] for r in rows]
                mutated[0][i] += 'x'
                p = self.invoke(text, {'rows': mutated})
                self.assertEqual(p.returncode, 1, i)
                self.assertIn(self.mod.COLS[i] if i else 'listed options', p.stdout)

    def test_extra_or_missing_rows_fail(self):
        rows = self.mod.predict(self.mod.parse_sa(sa()))
        for bad in ([], rows + [list(self.mod.UNKNOWN_ROW)], rows + [rows[0][:]]):
            p = self.invoke(sa(), {'rows': bad})
            self.assertEqual(p.returncode, 1)

    def test_seed_shape_is_mandatory_not_just_prediction_agreement(self):
        for text in (f'O|{ORS}|1|1|1|0|1;E;',     # not seeded
                     f'O|{ORS}|1|0|1|0|1;E;',     # dynamic but 1 still in use
                     f'O|{ORS}|0|0|0|0|1;E;',     # static but 0 already in use
                     f'O|{ORS}|0|1|1|0|1;E;',     # configured 1
                     sa(1, (1, 1)), sa(1, (0, 1)), sa(1, (1, 0)),
                     f'O|{ENCLAVE}|0|0|0|0|2;E;', 'E;'):
            p = self.invoke(text)
            self.assertEqual(p.returncode, 1, text)
            self.assertIn('seeded fixture', p.stdout, text)

    def test_malformed_json_duplicate_keys_and_nonfinite_fail_cleanly(self):
        for raw in ('', '[]', '{', '{"results": []}', '{"results": {"server": []}}',
                    '{"results":{"server":{"S75":NaN}}}', '{"x":Infinity}', '{"x":1e999}', '{"x":-1e999}',
                    '{"results":{"server":{"S75":{"rows":[]},"S75":{}}}}',
                    '{"results":{"server":{"S75":{"rows":[],"rows":[]}}}}',
                    '{"results":{"server":{},"server":{}}}'):
            p = self.invoke(raw=raw)
            self.assertEqual(p.returncode, 1, raw)
            self.assertEqual(len(p.stdout.splitlines()), 1, raw)
            self.assertTrue(p.stdout.startswith('FAIL:'), raw)
            self.assertEqual(p.stderr, '', raw)
        for result in ({'rows': 'x'}, {'rows': [None]}, {'rows': [[None] * 8]}, {'rows': [['a'] * 7]},
                       {'error': 'not judged'}, None):
            p = self.invoke(raw=json.dumps({'results': {'server': {'S75': result}}}))
            self.assertEqual(p.returncode, 1, result)
            self.assertEqual(p.stderr, '')

    def test_ascii_sa_parser_is_strict_and_bounded(self):
        for bad in ('-0', '-1', '+1', '01', '1.0', ' 1', '\u00b9', '\u0661', '2147483648', '9' * 5000):
            self.assertIsNone(self.mod._int(bad), bad)
            p = self.invoke(f'O|{ORS}|{bad}|0|1|0|1;E;')
            self.assertEqual(p.returncode, 1, bad)
            self.assertEqual(p.stderr, '')
        for text in ('', 'x', sa()[:-1], sa() + 'E;', sa().replace('E;', sa()),
                     sa().replace('|0|0|1|0|1;', '|0|0|2|0|1;'), sa().replace(ORS, 'unknown option'),
                     sa().replace('|0|0|1|', '|NULL|0|1|'), sa(1, (0, 0)).replace(ENCLAVE, ORS)):
            self.assertIsNone(self.mod.parse_sa(text), text)
            p = self.invoke(text)
            self.assertEqual(p.returncode, 1, text)
            self.assertEqual(p.stderr, '')

    def test_wrong_argv_fails(self):
        p = subprocess.run([sys.executable, '-I', str(ASSERT)], capture_output=True, text=True)
        self.assertEqual(p.returncode, 1)
        self.assertTrue(p.stdout.startswith('FAIL:'))


class SeedAndWiringTests(unittest.TestCase):
    def test_seed_scope(self):
        sql = SEED.read_text()
        self.assertIn('LAB ONLY. Never run this on a real server.', sql)
        self.assertEqual(sql.count('EXEC sp_configure'), 1)
        self.assertIn("EXEC sp_configure 'openrowset auto_create_statistics', 0;", sql)
        self.assertNotIn("sp_configure 'column encryption enclave type'", sql)
        self.assertNotIn("sp_configure 'show advanced options'", sql)
        self.assertEqual(sql.count('RECONFIGURE;'), 1)
        self.assertNotIn('WITH OVERRIDE', sql)
        self.assertNotIn('SHUTDOWN', sql)
        for phrase in ('show advanced options', 'min server memory (MB)', 'is_dynamic', 'minimum', 'maximum',
                       "name = 'column encryption enclave type'"):
            self.assertIn(phrase, sql)

    def test_seed_throw_codes_are_unique_across_seeds(self):
        codes = re.findall(r'THROW (\d+)', SEED.read_text())
        self.assertEqual(len(codes), len(set(codes)))
        self.assertGreaterEqual(len(codes), 5)
        for other in SEED.parent.glob('seed-*.sql'):
            if other != SEED:
                self.assertFalse(set(codes) & set(re.findall(r'THROW (\d+)', other.read_text())), other.name)

    def test_seed_order(self):
        sh = (ROOT / 'lab/run-lab.sh').read_text()
        at = sh.index('as_sa "$HERE/seed-enclaveors.sql"')
        for earlier in ('workers', 'polyexport', 'adr'):
            self.assertLess(sh.index(f'as_sa "$HERE/seed-{earlier}.sql"'), at, earlier)
        for later in ('tempbackup', 'numaph', 'plancache', 'triggers'):
            self.assertLess(at, sh.index(f'as_sa "$HERE/seed-{later}.sql"'), later)
        self.assertLess(at, sh.index('as_sa "$ROOT/sql/grant-reader.sql"'))

    def test_assert_wiring(self):
        sh = (ROOT / 'lab/run-lab.sh').read_text()
        at = sh.index('ENCLAVEORSREAD=$(echo')
        call = 'python3 "$HERE/assert-enclaveors.py" "$OUT/results.json" "$ENCLAVEORSREAD"'
        self.assertLess(sh.rindex('python3 -m sqlhc --server localhost --user hc_reader'), at)
        self.assertLess(at, sh.index(call))
        self.assertIn(call + '\nPASSED_ASSERTIONS+=("lab/assert-enclaveors.py")', sh)
        block = sh[at:sh.index(call)]
        for phrase in ("WHERE name IN ('column encryption enclave type', 'openrowset auto_create_statistics')",
                       "SELECT 'E;'", 'COLLATE DATABASE_DEFAULT', 'CAST(CAST(minimum AS bigint)',
                       'CAST(CAST(maximum AS bigint)', '-U sa -C -b', 'Proof 49', '*[!A-Za-z0-9_'):
            self.assertIn(phrase, block, phrase)
        from sqlhc import lab_proofs
        self.assertEqual(lab_proofs.REGISTRY['S75'], 'lab/assert-enclaveors.py')
        self.assertIn('lab/seed-enclaveors.sql', lab_proofs.COMMON)
        c = lab_proofs.COMMON
        self.assertLess(c.index('lab/seed-polyexport.sql'), c.index('lab/seed-enclaveors.sql'))
        self.assertEqual(subprocess.run(['bash', '-n', str(ROOT / 'lab/run-lab.sh')]).returncode, 0)

    def test_sa_read_whitelist_accepts_the_real_shape(self):
        # The driver's case pattern must let a real read through and refuse anything else.
        script = ('v="$1"; case "$v" in \'\'|*[!A-Za-z0-9_\\(\\)\\ \\|\\;-]*) echo bad;; *) echo ok;; esac')
        for text, want in ((sa(), 'ok'), (sa(0, (0, 0)), 'ok'), ('O|x$y|0;E;', 'bad'), ('', 'bad'),
                           ('O|a`b|0;E;', 'bad')):
            p = subprocess.run(['bash', '-c', script, '_', text], capture_output=True, text=True)
            self.assertEqual(p.stdout.strip(), want, text)


if __name__ == '__main__':
    unittest.main()
