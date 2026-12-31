"""Offline relational controls, not SQL Server execution or permission evidence."""
import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path

from kit_docs import kit_docs
from plain_tests import plain_tests
from sqlhc.checks import SERVER_CHECKS, DB_CHECKS
from sqlhc.runner import SEP, guard, run_check
from sqlhc.compare import KEY_COLS, CAPPED, compare
from sqlhc.summary import IMPACT

ROOT = Path(__file__).resolve().parents[1]
TEMP = 'tempdb metadata memory-optimized'
BACK = 'backup compression algorithm'


def check():
    return next((c for c in SERVER_CHECKS if c['id'] == 'S74'), None)


def run(temp=(0, 0), backup=(0, 0), temp_dyn=0, backup_dyn=1,
        temp_range=(0, 1), backup_range=(0, 3), skip=(), extra=()):
    with closing(sqlite3.connect(':memory:')) as con:
        con.create_function('SERVERPROPERTY', 1, lambda name: '16' if name == 'ProductMajorVersion' else None)
        con.execute("ATTACH DATABASE ':memory:' AS sys")
        con.execute('CREATE TABLE sys.configurations (name TEXT, value INTEGER, value_in_use INTEGER, '
                    'is_dynamic INTEGER, minimum INTEGER, maximum INTEGER)')
        for name, (iu, cfg), dyn, (lo, hi) in ((TEMP, temp, temp_dyn, temp_range),
                                             (BACK, backup, backup_dyn, backup_range)):
            if name not in skip:
                con.execute('INSERT INTO sys.configurations VALUES (?, ?, ?, ?, ?, ?)', (name, cfg, iu, dyn, lo, hi))
        for row in extra:
            con.execute('INSERT INTO sys.configurations VALUES (?, ?, ?, ?, ?, ?)', row)
        return [[str(v) for v in r] for r in con.execute(check()['sql'])]


def test_check_exists_and_zero_baseline_is_empty():
    c = check()
    assert c is not None, 'S74 is missing'
    assert c['area'] == 'Configuration'
    assert c['severity'] == 'low'
    assert c['cols'] == ['option', 'value_in_use', 'configured', 'in_use_detail', 'configured_detail', 'pending', 'note']
    guard(c['sql'])
    assert run() == []


def test_advisories_decode_both_values_and_pending_without_risk_claims():
    rows = run(temp=(0, 1), backup=(1, 2))
    assert [r[0] for r in rows] == [BACK, TEMP]
    b, t = rows
    assert b[1:6] == ['1', '2', 'MS_XPRESS (default algorithm)', 'Intel QAT (QAT_DEFLATE)',
                      'configured value waits for RECONFIGURE']
    assert t[1:6] == ['0', '1', 'off', 'on', 'configured value waits for a service restart (static option)']
    assert 'latch contention' in t[6] and 'memory' in t[6] and 'feature limits' in t[6]
    assert 'restore compatibility' in b[6]
    assert 'may be deliberate' in t[6] and 'may be deliberate' in b[6]
    for value, label in ((1, 'MS_XPRESS (default algorithm)'), (2, 'Intel QAT (QAT_DEFLATE)'),
                         (3, 'ZSTD (SQL Server 2025+)'), (4, 'unassessed algorithm 4'),
                         (2147483647, 'unassessed algorithm 2147483647')):
        b = run(backup=(value, value), backup_range=(0, 2147483647))[0]
        assert b[3:6] == [label, label, 'none']
        assert 'nondefault' not in b[6] and 'risky' not in b[6]
    b = run(backup=(0, 1))[0]
    assert b[3] == 'MS_XPRESS baseline (0: no explicit algorithm selection)'
    assert b[4] == 'MS_XPRESS (default algorithm)'
    assert 'does not prove whether backups use compression' in b[6]
    assert run(temp=(1, 0))[0][1:6] == ['1', '0', 'on', 'off',
                                                    'configured value waits for a service restart (static option)']
    assert run(temp=(0, 1), temp_dyn=1)[0][5] == 'configured value waits for RECONFIGURE'
    assert run(backup=(2, 0), backup_dyn=0)[0][5].endswith('(static option)')


class Conn:
    def __init__(self, rows):
        self.out = '\n'.join(SEP.join(r) for r in rows)

    def query(self, sql, db):
        return 0, self.out, ''


def test_malformed_catalog_rows_are_not_judged_even_with_valid_duplicate():
    cases = [dict(skip=(TEMP,)), dict(skip=(BACK,)), dict(skip=(TEMP, BACK))]
    for opt, prefix in ((TEMP, 'temp'), (BACK, 'backup')):
        for value in ((None, 0), (0, None), (-1, 0), (0, 4)):
            cases.append({prefix: value})
        for dyn in (None, -1, 2):
            cases.append({prefix + '_dyn': dyn})
        for bounds in ((None, 3), (0, None), (2, 1)):
            cases.append({prefix + '_range': bounds})
        for cfg, iu in ((0, 0), (None, None), (9, 9)):
            cases.append(dict(extra=[(opt, cfg, iu, 0, 0, 1)]))
    for kw in cases:
        rows = run(**kw)
        assert any(r[1] == 'unknown' for r in rows), kw
        got = run_check(Conn(rows), check(), 'master')
        assert got['error'].startswith(check()['unjudged']['error']), kw
        assert got['rows'] == [r for r in rows if r[1] != 'unknown'], kw
    assert run(temp=(2, 2), temp_range=(0, 2))[0][1:3] == ['2', '2']
    assert run(extra=[('backup compression default', 1, 1, 1, 0, 1),
                      (TEMP + ' lookalike', 1, 1, 0, 0, 1)]) == []


def test_integration_advice_and_sample_are_honest():
    c = check()
    assert KEY_COLS.get('S74') == ['option']
    assert 'S74' not in CAPPED
    assert len(SERVER_CHECKS + DB_CHECKS) == 84
    assert len(IMPACT['S74']) <= 220
    assert IMPACT['S74'].endswith('.')
    fix = c['fix']
    for phrase in ('owner', 'do not disable solely because it is listed', 'latch contention',
                   'memory', 'feature limits', 'owner-planned service restart', '1 is default MS_XPRESS',
                   'restore compatibility', 'monitor workload', 'Record', 'QAT', 'ZSTD',
                   'does not prove whether backups use compression'):
        assert phrase in fix
    assert 'WITH OVERRIDE' not in fix and 'SHUTDOWN' not in fix
    sources = set(re.findall(r'FROM\s+(sys\.[a-z_]+)', c['sql']))
    assert sources == {'sys.configurations'}
    for other in SERVER_CHECKS + DB_CHECKS:
        if other['id'] != 'S74':
            assert TEMP not in other['sql'] and BACK not in other['sql']
    sample = json.loads((ROOT / 'docs/sample-results.json').read_text())
    # Lab run 2026-12-07 (proof 48): tempdb metadata 1 configured, 0 in use (pending restart).
    assert 'error' not in sample['results']['server']['S74']
    assert [(r[0], r[1], r[2]) for r in sample['results']['server']['S74']['rows']] == [('tempdb metadata memory-optimized', '0', '1')]
    assert 'S74' in sample['lab_proofs']
    text = re.sub(r'\s+', ' ', kit_docs())
    for phrase in (f'{len(SERVER_CHECKS) + len(DB_CHECKS)} single `SELECT` checks', '| S74 |', 'S74 (low)', 'Lab proof 48',
                   'lab/seed-tempbackup.sql', 'lab/assert-tempbackup.py', 'The sample report shows the lab result: S74 lists',
                   '1 is default MS_XPRESS', 'no explicit algorithm selection'):
        assert phrase in text


def test_compare_pending_transition_is_changed_not_fixed_and_new():
    def result(rows):
        return {'tool': 'sqlhc', 'version': 'x', 'server': 'lab', 'started': '2026-12-07 09:00:00',
                'secs': 1, 'dbs': [], 'skipped_dbs': [], 'full_query_text': False,
                'results': {'server': {c['id']: {'rows': rows if c['id'] == 'S74' else []}
                                       for c in SERVER_CHECKS}, 'db': {}}}
    before, after = run(temp=(0, 1)), run(temp=(1, 1))
    items = [x for x in compare(result(before), result(after))['items'] if x['check'] == 'S74']
    assert [x['status'] for x in items] == ['changed']


load_tests = plain_tests(globals())  # for unittest; pytest finds the functions itself
