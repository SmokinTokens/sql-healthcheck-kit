"""Offline tests for proposed proof 48; no live SQL Server run is claimed."""
import importlib.util
import itertools
import json
import re
import sqlite3
import subprocess
import sys
from contextlib import closing

from plain_tests import plain_tests
from test_s74_tempbackup import ROOT, TEMP, BACK, check, run

ASSERT = ROOT / 'lab/assert-tempbackup.py'
SEED = ROOT / 'lab/seed-tempbackup.sql'


def module():
    assert ASSERT.exists(), 'S74 lab assertion is missing'
    spec = importlib.util.spec_from_file_location('assert_tempbackup', ASSERT)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def sa(b=0):
    return f'O|{TEMP}|0|1|0|0|1;O|{BACK}|{b}|{b}|1|0|3;E;'


def invoke(tmp_path, text=None, rows=None, raw=None):
    mod = module()
    text = sa() if text is None else text
    path = tmp_path / 'results.json'
    if raw is None:
        parsed = mod.parse_sa(text)
        raw = json.dumps({'results': {'server': {'S74': {'rows': mod.predict(parsed or mod.parse_sa(sa()))}
                                               if rows is None else rows}}})
    path.write_text(raw)
    return subprocess.run([sys.executable, '-I', str(ASSERT), str(path), text], capture_output=True, text=True)


def test_prediction_matches_shipped_sql_all_branches():
    mod = module()
    assert mod.COLS == check()['cols']
    for ti, tc, bi, bc, td, bd in itertools.product((0, 1, 2), (0, 1), range(5), range(4), (0, 1), (0, 1)):
        opts = {TEMP: (ti, tc, td, 0, 1), BACK: (bi, bc, bd, 0, 3)}
        assert mod.predict(opts) == run(temp=(ti, tc), backup=(bi, bc), temp_dyn=td, backup_dyn=bd)
    for name in (TEMP, BACK):
        opts = mod.parse_sa(sa())
        del opts[name]
        assert mod.predict(opts) == run(temp=(0, 1), skip=(name,))
    for value in (4, 32768, 2147483647):
        opts = {TEMP: (0, 1, 0, 0, 1), BACK: (value, value, 1, 0, value)}
        assert mod.predict(opts) == run(temp=(0, 1), backup=(value, value), backup_range=(0, value))


def test_gate_accepts_both_unchanged_baselines_and_compares_every_column(tmp_path):
    mod = module()
    for baseline in (0, 1):
        text = sa(baseline)
        p = invoke(tmp_path, text)
        assert p.returncode == 0, p.stdout + p.stderr
        assert p.stdout.startswith('proof: hc_reader ran S74')
        assert 'offline only' in p.stdout
        assert f'backup compression algorithm {baseline} configured with {baseline} in use' in p.stdout
        rows = mod.predict(mod.parse_sa(text))
        for n, i in itertools.product(range(len(rows)), range(mod.WIDTH)):
            mutated = [r[:] for r in rows]
            mutated[n][i] += 'x'
            p = invoke(tmp_path, text, {'rows': mutated})
            assert p.returncode == 1, (n, i)
            assert mod.COLS[i] in p.stdout if i else 'listed options' in p.stdout


def test_seed_shape_is_mandatory_not_just_prediction_agreement(tmp_path):
    for text in (sa().replace('|0|1|0|', '|1|1|0|'), sa().replace('|0|1|0|', '|0|0|0|'),
                 sa().replace('|0|1|0|', '|0|1|1|'), sa(2), sa(3),
                 sa().replace(f'{BACK}|0|0|', f'{BACK}|0|1|'),
                 sa().replace(f'{BACK}|0|0|', f'{BACK}|1|0|'),
                 f'O|{TEMP}|0|1|0|0|1;E;', 'E;'):
        p = invoke(tmp_path, text)
        assert p.returncode == 1
        assert 'seeded fixture' in p.stdout
    for field in ('|0|1;O|', '|0|3;E;'):
        p = invoke(tmp_path, sa(1).replace(field, '|0|0;' + ('O|' if field.endswith('O|') else 'E;')))
        assert p.returncode == 1


def test_malformed_json_duplicate_keys_and_nonfinite_fail_cleanly(tmp_path):
    for raw in ('', '[]', '{', '{"results": []}', '{"results": {"server": []}}',
                '{"results":{"server":{"S74":NaN}}}', '{"x":Infinity}', '{"x":1e999}',
                '{"x":-1e999}', '{"results":{"server":{"S74":{"rows":[]},"S74":{}}}}',
                '{"results":{"server":{"S74":{"rows":[],"rows":[]}}}}',
                '{"results":{"server":{},"server":{}}}'):
        p = invoke(tmp_path, raw=raw)
        assert p.returncode == 1
        assert len(p.stdout.splitlines()) == 1 and p.stdout.startswith('FAIL:')
        assert not p.stderr
    for result in ({'rows': []}, {'rows': 'x'}, {'rows': [None]}, {'rows': [[None]*7]},
                   {'error': 'not judged'}, None):
        raw = json.dumps({'results': {'server': {'S74': result}}})
        p = invoke(tmp_path, raw=raw)
        assert p.returncode == 1 and not p.stderr


def test_ascii_sa_parser_is_strict_and_bounded(tmp_path):
    mod = module()
    for bad in ('-0', '-1', '+1', '01', '1.0', ' 1', '\u00b9', '\u0661', '2147483648', '9'*5000):
        assert mod._int(bad) is None
        p = invoke(tmp_path, sa().replace('|0|1|0|', f'|{bad}|1|0|'))
        assert p.returncode == 1 and not p.stderr
    for text in ('', 'x', sa()[:-1], sa()+'E;', sa().replace('E;', sa()),
                 sa().replace('|0|1|0|', '|0|1|2|'), sa().replace(TEMP, 'unknown option'),
                 sa().replace('|0|1|0|', '|NULL|1|0|')):
        p = invoke(tmp_path, text)
        assert p.returncode == 1 and not p.stderr


def test_seed_and_wiring_guard_scope_and_order():
    assert SEED.exists(), 'S74 seed is missing'
    sql = SEED.read_text()
    assert 'LAB ONLY. Never run this on a real server.' in sql
    assert sql.count('EXEC sp_configure') == 1
    assert "EXEC sp_configure 'tempdb metadata memory-optimized', 1;" in sql
    assert 'RECONFIGURE;' not in sql and 'SHUTDOWN' not in sql
    for phrase in ('show advanced options', 'min server memory (MB)', 'is_dynamic', 'minimum', 'maximum'):
        assert phrase in sql
    codes = re.findall(r'THROW (\d+)', sql)
    assert len(codes) == len(set(codes)) >= 5
    for other in SEED.parent.glob('seed-*.sql'):
        if other != SEED:
            assert not set(codes) & set(re.findall(r'THROW (\d+)', other.read_text()))
    sh = (ROOT / 'lab/run-lab.sh').read_text()
    at = sh.index('as_sa "$HERE/seed-tempbackup.sql"')
    assert sh.index('as_sa "$HERE/seed-polyexport.sql"') < at
    for later in ('numaph', 'plancache', 'triggers'):
        assert at < sh.index(f'as_sa "$HERE/seed-{later}.sql"')
    at = sh.index('TEMPBACKREAD=$(echo')
    call = 'python3 "$HERE/assert-tempbackup.py" "$OUT/results.json" "$TEMPBACKREAD"'
    assert sh.rindex('python3 -m sqlhc --server localhost --user hc_reader') < at < sh.index(call)
    assert call + '\nPASSED_ASSERTIONS+=("lab/assert-tempbackup.py")' in sh
    block = sh[at:sh.index(call)]
    for phrase in ("WHERE name IN ('tempdb metadata memory-optimized', 'backup compression algorithm')",
                   "SELECT 'E;'", 'COLLATE DATABASE_DEFAULT', 'CAST(CAST(minimum AS bigint)',
                   'CAST(CAST(maximum AS bigint)', '-U sa -C -b', 'Proof 48'):
        assert phrase in block
    from sqlhc import lab_proofs
    assert lab_proofs.REGISTRY['S74'] == 'lab/assert-tempbackup.py'
    assert 'lab/seed-tempbackup.sql' in lab_proofs.COMMON
    assert subprocess.run(['bash', '-n', str(ROOT/'lab/run-lab.sh')]).returncode == 0


def seed_throws(code, rows, baseline=0):
    """Execute the shipped IF predicate on SQLite: relational/offline evidence only."""
    text = SEED.read_text()
    end = text.index('THROW ' + str(code))
    start = text.rindex('\nIF ', 0, end) + 4
    predicate = text[start:end].strip()
    with closing(sqlite3.connect(':memory:')) as con:
        con.execute("ATTACH DATABASE ':memory:' AS sys")
        con.execute('CREATE TABLE sys.configurations (name TEXT, value INTEGER, value_in_use INTEGER, '
                    'is_dynamic INTEGER, minimum INTEGER, maximum INTEGER)')
        con.executemany('INSERT INTO sys.configurations VALUES (?, ?, ?, ?, ?, ?)', rows)
        return bool(con.execute('SELECT CASE WHEN ' + predicate + ' THEN 1 ELSE 0 END',
                                {'baseline': baseline}).fetchone()[0])


def test_seed_tempdb_requires_fresh_static_valid_singleton():
    good = (TEMP, 0, 0, 0, 0, 1)
    assert not seed_throws(50290, [good])
    assert seed_throws(50290, [])
    assert seed_throws(50290, [good, good])
    for col, bad in ((1, 1), (2, 1), (3, 1), (4, None), (5, None), (5, 0)):
        row = list(good)
        row[col] = bad
        assert seed_throws(50290, [row]), (col, bad)
    assert not seed_throws(50294, [(TEMP, 1, 0, 0, 0, 1)])
    for cfg, iu, dyn in ((0, 0, 0), (1, 1, 0), (1, 0, 1)):
        assert seed_throws(50294, [(TEMP, cfg, iu, dyn, 0, 1)])


def test_seed_backup_is_valid_baseline_and_stays_unchanged():
    for baseline in (0, 1):
        row = (BACK, baseline, baseline, 1, 0, 3)
        assert not seed_throws(50291, [row])
        assert not seed_throws(50295, [row], baseline)
        assert seed_throws(50291, [row, row])
        assert seed_throws(50295, [(BACK, 1-baseline, 1-baseline, 1, 0, 3)], baseline)
    for cfg, iu in ((2, 2), (3, 3), (1, 0), (0, 1), (None, None)):
        assert seed_throws(50291, [(BACK, cfg, iu, 1, 0, 3)])
    assert seed_throws(50291, [])
    assert seed_throws(50291, [(BACK, 1, 1, 1, 0, 0)])


def test_seed_advanced_gate_and_pending_dynamic_exception():
    for cfg, iu in itertools.product((0, 1), repeat=2):
        assert seed_throws(50292, [('show advanced options', cfg, iu, 1, 0, 1)]) == (cfg != 1 or iu != 1)
    for rows, throws in (([], False), ([('other', 2, 1, 1, 0, 3)], True),
                         ([('other', 2, 1, 0, 0, 3)], False),
                         ([('min server memory (MB)', 0, 8, 1, 0, 99)], False),
                         ([('min server memory (MB)', 0, 16, 1, 0, 99)], False),
                         ([('min server memory (MB)', 0, 32, 1, 0, 99)], True)):
        assert seed_throws(50293, rows) == throws


def test_gate_rejects_added_duplicate_or_unknown_rows(tmp_path):
    mod = module()
    rows = mod.predict(mod.parse_sa(sa(1)))
    for extra in (rows[:1], [mod.UNKNOWN_ROW], [[BACK, '0', '0', 'x', 'x', 'none', 'x']]):
        p = invoke(tmp_path, sa(1), {'rows': rows + extra})
        assert p.returncode == 1 and not p.stderr
    assert mod._int('2147483647') == 2147483647
    # Numeric syntax is checked in every field, not only the in-use value.
    parts = sa().split(';')[0].split('|')
    for index in range(2, 7):
        changed = parts[:]
        changed[index] = '\u00b9'
        assert mod.parse_sa('|'.join(changed) + ';E;') is None


def test_json_guards_cannot_be_hidden_by_a_later_valid_result(tmp_path):
    mod = module()
    rows = json.dumps(mod.predict(mod.parse_sa(sa())))
    good = '{"results":{"server":{"S74":{"rows":' + rows + '}}}}'
    for raw in (
        '{"results":{"server":{"S74":{"error":"boom"},"S74":{"rows":' + rows + '}}}}',
        '{"results":{"server":{"S74":{"rows":[],"rows":' + rows + '}}}}',
        '{"results":{"server":{},"server":{"S74":{"rows":' + rows + '}}}}',
    ):
        p = invoke(tmp_path, raw=raw)
        assert p.returncode == 1
        assert p.stdout.strip() == 'FAIL: cannot read results JSON' and not p.stderr
    for number in ('NaN', 'Infinity', '-Infinity', '1e999', '-1e999'):
        p = invoke(tmp_path, raw='{"secs":' + number + ',' + good[1:])
        assert p.returncode == 1
        assert p.stdout.strip() == 'FAIL: cannot read results JSON' and not p.stderr
    assert invoke(tmp_path, raw='{"secs":1.5,' + good[1:]).returncode == 0
    for args in ([], [str(tmp_path/'missing.json'), sa()], ['x']):
        p = subprocess.run([sys.executable, '-I', str(ASSERT)] + args, capture_output=True, text=True)
        assert p.returncode == 1 and p.stdout.startswith('FAIL:') and not p.stderr


load_tests = plain_tests(globals())  # for unittest; pytest finds the functions itself
