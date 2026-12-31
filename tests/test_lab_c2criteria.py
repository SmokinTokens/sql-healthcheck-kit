"""Offline gate tests for the baseline-only S76 lab proof; no SQL Server execution."""
import importlib.util
import itertools
import json
from contextlib import closing
from pathlib import Path
import subprocess
import sys
import tempfile

from plain_tests import plain_tests
from test_s76_c2criteria import C2, CC, check, run

ROOT = Path(__file__).resolve().parents[1]
ASSERT = ROOT / 'lab/assert-c2criteria.py'
SA = 'O|c2 audit mode|0|0|0|0|1;O|common criteria compliance enabled|0|0|0|0|1;E;'


def module():
    spec = importlib.util.spec_from_file_location('assert_c2criteria', ASSERT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def invoke(rows=None, sa=SA, raw=None):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / 'results.json'
        path.write_text(raw if raw is not None else json.dumps({'results': {'server': {'S76': {'rows': rows}}}}))
        result = subprocess.run([sys.executable, '-I', str(ASSERT), str(path), sa], capture_output=True, text=True)
        return result.returncode, result.stdout, result.stderr


def test_baseline_proof_and_prediction_agree_with_sql():
    assert ASSERT.is_file(), 'S76 lab assertion is missing'
    mod = module()
    assert mod.COLS == check()['cols']
    assert invoke([])[:2] == (0, 'proof: hc_reader ran S76 and matched sa on both unchanged off controls; enabled and pending branches are proven offline only\n')
    for ci, cc, ki, kc in itertools.product((0, 1, 2), repeat=4):
        opts = {C2: (ci, cc, 0, 0, 1), CC: (ki, kc, 0, 0, 1)}
        assert mod.predict(opts) == run(c2=(ci, cc), cc=(ki, kc))
    for name in (C2, CC):
        for metadata in ((0, 0, 0), (0, 1, 0), (1, 0, 1), (None, 0, 1), (0, None, 1), (0, 0, None)):
            opts = {C2: (0, 0, 0, 0, 1), CC: (0, 0, 0, 0, 1)}
            opts[name] = (0, 0, *metadata)
            assert mod.predict(opts) == run(metadata={name: metadata})
        opts = {C2: (0, 0, 0, 0, 1), CC: (0, 0, 0, 0, 1)}
        del opts[name]
        assert mod.predict(opts) == run(skip=(name,))


def test_each_column_is_compared_even_for_offline_enabled_rows():
    assert ASSERT.is_file()
    mod = module()
    enabled = SA.replace('|0|0|0|', '|1|1|0|')
    rows = mod.predict(mod.parse_sa(enabled))
    assert len(rows) == 2
    # Correct enabled rows still cannot become a live baseline proof.
    assert 'baseline' in invoke(rows, enabled)[1]
    for row_index, col in itertools.product(range(2), range(mod.WIDTH)):
        corrupted = [list(r) for r in rows]
        corrupted[row_index][col] += 'x'
        rc, out, err = invoke(corrupted, enabled)
        assert rc == 1 and not err
        assert ('listed options' if col == 0 else mod.COLS[col]) in out


def refused(raw):
    assert ASSERT.is_file()
    rc, out, err = invoke(raw=raw)
    assert rc == 1 and out.startswith('FAIL:') and not err


def test_results_with_an_empty_file_are_refused():
    refused('')


def test_results_with_a_list_are_refused():
    refused('[]')


def test_results_with_an_empty_object_are_refused():
    refused('{}')


def test_results_with_nan_are_refused():
    refused('{"results":{"server":{"S76":NaN}}}')


def test_results_with_a_repeated_check_are_refused():
    refused('{"results":{"server":{"S76":{"rows":[]},"S76":{"rows":[]}}}}')


def test_results_with_repeated_rows_are_refused():
    refused('{"results":{"server":{"S76":{"rows":[],"rows":[]}}}}')


def test_results_with_a_repeated_server_are_refused():
    refused('{"results":{"server":{},"server":{"S76":{"rows":[]}}}}')


def test_results_with_infinity_elsewhere_are_refused():
    refused('{"other": Infinity,"results":{"server":{"S76":{"rows":[]}}}}')


def test_results_with_a_number_out_of_range_are_refused():
    refused('{"other": 1e999,"results":{"server":{"S76":{"rows":[]}}}}')


def test_results_with_an_error_beside_rows_are_refused():
    refused('{"results":{"server":{"S76":{"error":"bad","rows":[]}}}}')


def test_results_with_a_short_row_are_refused():
    refused('{"results":{"server":{"S76":{"rows":[[0]]}}}}')


def test_strict_sa_numbers_and_baseline_gates():
    assert ASSERT.is_file()
    mod = module()
    for bad in ('-0', '-1', '+1', '01', '1.0', ' 1', '\u0661', '\u00b9', '9' * 5000, '2147483648', 'NULL'):
        for field in (2, 3, 4, 5, 6):
            parts = SA.split(';')[0].split('|')
            parts[field] = bad
            sa = '|'.join(parts) + ';' + SA.split(';', 1)[1]
            rc, out, err = invoke([], sa)
            assert rc == 1 and out.startswith('FAIL:') and not err
    for sa in ('', 'E;', SA[:-1], SA + 'E;', SA.replace('E;', SA.split(';')[0] + ';E;'),
               SA.replace('audit mode', 'audit mode extra'), SA.replace('|0|0|0|0|1', '|0|0|1|0|1'),
               SA.replace('|0|0|0|0|1', '|0|0|0|1|0')):
        rc, out, err = invoke([], sa)
        assert rc == 1 and out.startswith('FAIL:') and not err
    assert mod._int('2147483647') == 2147483647
    assert mod._int('0') == 0
    assert invoke([['unexpected'] * 7])[0] == 1
    assert invoke([], SA.replace('|0|0|0|0|1', '|0|1|0|0|1'))[0] == 1


def test_seed_and_driver_preserve_unsafe_options_and_register_proof():
    seed_path = ROOT / 'lab/seed-c2criteria.sql'
    assert seed_path.is_file(), 'S76 safe baseline seed is missing'
    seed = seed_path.read_text()
    for bad in ('EXEC sp_configure', 'RECONFIGURE;', 'WITH OVERRIDE'):
        assert bad not in seed
    for phrase in ('LAB ONLY. Never run this on a real server.', 'CAST(value AS bigint) = 0',
                   'CAST(value_in_use AS bigint) = 0', 'CAST(is_dynamic AS int) = 0',
                   'CAST(minimum AS bigint)', 'CAST(maximum AS bigint)', "name = 'c2 audit mode'",
                   "name = 'common criteria compliance enabled'"):
        assert phrase in seed
    sh = (ROOT / 'lab/run-lab.sh').read_text()
    assert sh.index('as_sa "$HERE/seed-c2criteria.sql"') < sh.index('as_sa "$HERE/seed-plancache.sql"')
    call = 'python3 "$HERE/assert-c2criteria.py" "$OUT/results.json" "$C2READ"'
    assert call + '\nPASSED_ASSERTIONS+=("lab/assert-c2criteria.py")' in sh
    read = sh[sh.index('C2READ=$(echo'):sh.index(call)]
    for phrase in ('-U sa -C -b', 'COLLATE DATABASE_DEFAULT', 'nvarchar(128)', 'Proof 49',
                   "WHERE name IN ('c2 audit mode', 'common criteria compliance enabled')", "SELECT 'E;'",
                   'CAST(CAST(minimum AS bigint)', 'CAST(CAST(maximum AS bigint)'):
        assert phrase in read
    from sqlhc.lab_proofs import COMMON, REGISTRY
    assert REGISTRY['S76'] == 'lab/assert-c2criteria.py'
    assert 'lab/seed-c2criteria.sql' in COMMON


def test_seed_guard_executes_offline_and_refuses_duplicates_nulls_or_any_enablement():
    import re
    import sqlite3

    seed = (ROOT / 'lab/seed-c2criteria.sql').read_text()
    condition = seed.split('\nIF ', 1)[1].split('\n  THROW ', 1)[0]
    baseline = [(C2, 0, 0, 0, 0, 1), (CC, 0, 0, 0, 0, 1)]
    def refuses(rows):
        with closing(sqlite3.connect(':memory:')) as con:
            con.execute("ATTACH DATABASE ':memory:' AS sys")
            con.execute('CREATE TABLE sys.configurations (name TEXT, value INTEGER, value_in_use INTEGER, '
                        'is_dynamic INTEGER, minimum INTEGER, maximum INTEGER)')
            con.executemany('INSERT INTO sys.configurations VALUES (?, ?, ?, ?, ?, ?)', rows)
            return bool(con.execute('SELECT ' + condition).fetchone()[0])
    assert not refuses(baseline)
    for index in (0, 1):
        assert refuses([baseline[index]])
        for extra in (baseline[index], (baseline[index][0], None, None, 0, 0, 1),
                      (baseline[index][0], 2, 2, 0, 0, 1)):
            assert refuses(baseline + [extra])
        for field in range(1, 6):
            for value in (None, -1, 2):
                rows = [list(row) for row in baseline]
                rows[index][field] = value
                # Wider row bounds are legitimate metadata; all other mutations fail.
                assert refuses(rows) == ((field, value) not in ((4, -1), (5, 2))), (index, field, value)
        for iu, cfg in ((0, 1), (1, 0), (1, 1)):
            rows = [list(row) for row in baseline]
            rows[index][1:3] = [cfg, iu]
            assert refuses(rows)
    mine = set(re.findall(r'THROW (\d+)', seed))
    assert len(mine) == 1
    for other in (ROOT / 'lab').glob('seed-*.sql'):
        if other.name != 'seed-c2criteria.sql':
            assert not mine.intersection(re.findall(r'THROW (\d+)', other.read_text())), other.name


load_tests = plain_tests(globals())  # for unittest; pytest finds the functions itself
