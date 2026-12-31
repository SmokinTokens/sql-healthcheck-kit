"""Offline relational tests: shipped SQL on SQLite, not SQL Server execution."""
import sqlite3
from contextlib import closing

from kit_docs import kit_docs
from plain_tests import plain_tests
from sqlhc.checks import SERVER_CHECKS

C2 = 'c2 audit mode'
CC = 'common criteria compliance enabled'


def check():
    return next((c for c in SERVER_CHECKS if c['id'] == 'S76'), None)


def run(c2=(0, 0), cc=(0, 0), skip=(), extra=(), metadata=None):
    with closing(sqlite3.connect(':memory:')) as con:
        con.create_function('SERVERPROPERTY', 1, lambda p: None)
        con.execute("ATTACH DATABASE ':memory:' AS sys")
        con.execute('CREATE TABLE sys.configurations (name TEXT, value INTEGER, value_in_use INTEGER, '
                    'is_dynamic INTEGER, minimum INTEGER, maximum INTEGER)')
        for name, (iu, cfg) in ((C2, c2), (CC, cc)):
            if name not in skip:
                dyn, lo, hi = (metadata or {}).get(name, (0, 0, 1))
                con.execute('INSERT INTO sys.configurations VALUES (?, ?, ?, ?, ?, ?)',
                            (name, cfg, iu, dyn, lo, hi))
        for row in extra:
            con.execute('INSERT INTO sys.configurations VALUES (?, ?, ?, ?, ?, ?)', row)
        return [[str(v) for v in row] for row in con.execute(check()['sql']).fetchall()]


def test_c2_active_and_configured_are_medium_concern():
    c = check()
    assert c is not None, 'S76 is absent from the catalog'
    assert c['severity'] == 'medium'
    assert run() == []
    for iu, cfg in ((1, 1), (0, 1), (1, 0)):
        row, = run(c2=(iu, cfg))
        assert row[:5] == [C2, str(iu), str(cfg), '0', 'medium']
        assert row[5] == ('none' if iu == cfg else 'configured value waits for a service restart (static option)')


def test_common_criteria_low_informational_concern_not_info():
    for iu, cfg in ((1, 1), (0, 1), (1, 0)):
        row, = run(cc=(iu, cfg))
        assert row[:5] == [CC, str(iu), str(cfg), '0', 'low']
        assert row[5] == ('none' if iu == cfg else 'configured value waits for a service restart (static option)')
        if iu:
            for phrase in ('residual information protection', 'login statistics', 'table-level DENY', 'column-level GRANT'):
                assert phrase in row[6]


def test_bad_metadata_never_passes_clean():
    from sqlhc.runner import SEP, run_check

    class Conn:
        def __init__(self, rows):
            self.rows = rows

        def query(self, sql, db):
            return 0, '\n'.join(SEP.join(r) for r in self.rows) + f'\n\n({len(self.rows)} rows affected)\n', ''

    cases = []
    for name in (C2, CC):
        cases.append(dict(skip=(name,)))
        for bad in ((name, 0, 0, 0, 0, 1), (name, None, None, 0, 0, 1), (name, 2, 2, 0, 0, 1)):
            cases.append(dict(extra=[bad]))
        for metadata in ((None, 0, 1), (2, 0, 1), (1, 0, 1), (0, None, 1), (0, 0, None),
                         (0, 1, 0), (0, 1, 1)):
            cases.append(dict(metadata={name: metadata}))
        for val, iu in ((None, 0), (0, None), (2, 0), (0, 2), (-1, 0), (0, -1)):
            cases.append(dict(skip=(name,), extra=[(name, val, iu, 0, 0, 1)]))
    for kwargs in cases:
        rows = run(**kwargs)
        assert any(r[1] == 'unknown' for r in rows), kwargs
        got = run_check(Conn(rows), check(), 'master')
        assert got['error'].startswith(check()['unjudged']['error']), kwargs
        assert got['rows'] == [r for r in rows if r[1] != 'unknown'], kwargs


def test_catalog_compare_advice_and_documentation():
    import re
    from pathlib import Path
    from sqlhc.checks import DB_CHECKS
    from sqlhc.compare import CAPPED, KEY_COLS, compare
    from sqlhc.runner import guard, findings_of
    from sqlhc.summary import IMPACT

    c = check()
    guard(c['sql'])
    assert c['area'] == 'Security'
    assert KEY_COLS['S76'] == ['option']
    assert 'S76' not in CAPPED
    assert len(IMPACT['S76']) <= 220
    assert 'owner' in IMPACT['S76']
    for other in SERVER_CHECKS + DB_CHECKS:
        if other['id'] != 'S76':
            for name in (C2, CC):
                assert name not in other['sql']
    def data(rows):
        server = {c['id']: {'rows': []} for c in SERVER_CHECKS}
        server['S76'] = {'rows': rows}
        return {'dbs': [], 'skipped_dbs': [], 'results': {'server': server, 'db': {}}}
    before, after = data(run(cc=(0, 1))), data(run(cc=(1, 1)))
    assert [i['status'] for i in compare(before, after)['items'] if i['check'] == 'S76'] == ['changed']
    assert any(f[0]['id'] == 'S76' for f in findings_of(before))
    fix = re.sub(r'\s+', ' ', c['fix'])
    for phrase in ('owner-approved', 'do not automatically disable', 'deprecated', 'SQL Server Audit',
                   'performance', 'storage', 'retention', 'shut down', 'residual information protection',
                   'login statistics', 'table-level DENY', 'column-level GRANT', 'policy', 'restart',
                   'does not prove compliance or security'):
        assert phrase in fix, phrase
    readme = re.sub(r'\s+', ' ', kit_docs())
    for phrase in ('| S76 |', 'Lab proof 49', 'lab/seed-c2criteria.sql', 'lab/assert-c2criteria.py',
                   'enabled and pending branches have offline tests only', 'S76 ran with both options off',
                   f'{len(SERVER_CHECKS) + len(DB_CHECKS)} single `SELECT` checks'):
        assert phrase in readme, phrase


def test_actual_severity_across_reports_and_comparison():
    from test_sqlhc import ReportTests
    from sqlhc.runner import findings_of, render_markdown
    from sqlhc.html_report import render_html
    from sqlhc.compare import compare

    def data(rows=None, error=None):
        d = ReportTests()._clean()
        d['results']['server']['S76'] = {'error': error} if error else {'rows': rows or []}
        return d

    for state in ((1, 1), (0, 1), (1, 0)):
        for mixed in (False, True):
            rows = run(cc=state, c2=state if mixed else (0, 0))
            after = data(rows)
            findings = [f for f in findings_of(after) if f[0]['id'] == 'S76']
            expected = {'high': 0, 'medium': int(mixed), 'low': 1}
            assert {f[0]['severity'] for f in findings} == ({'medium', 'low'} if mixed else {'low'})
            for chk, _, group in findings:
                assert all(chk['severity'] == ('low' if r[0] == CC else 'medium') for r in group)
            md, counts, errors = render_markdown(after)
            html, html_counts, html_errors = render_html(after)
            assert counts == html_counts == expected
            assert not errors and not html_errors
            assert '### S76 [LOW]' in md
            assert '<section class="card low"><h3><span class="sev low">LOW</span>S76 ' in html
            assert '2 places' not in md and '2 places' not in html
            if mixed:
                assert '(Security, medium,' in md
                assert '(Security, medium,' in html
            if not mixed:
                assert '### S76 [MEDIUM]' not in md
                assert '(Security, low,' in md and '(Security, low,' in html
            for before, statuses in ((data(), {'new'}), (after, {'unchanged'}),
                                     (data(error='not judged'), {'unknown'})):
                diff = compare(before, after)
                items = [i for i in diff['items'] if i['check'] == 'S76' and i['after']]
                assert {i['status'] for i in items} == statuses
                assert diff['open_by_severity'] == expected
                assert all(i['severity'] == ('low' if i['after'][0] == CC else 'medium') for i in items)
            fixed = [i for i in compare(after, data())['items'] if i['check'] == 'S76']
            assert all(i['status'] == 'fixed' and i['severity'] == ('low' if i['before'][0] == CC else 'medium')
                       for i in fixed)
    changed = [i for i in compare(data(run(cc=(0, 1))), data(run(cc=(1, 1))))['items']
               if i['check'] == 'S76']
    assert len(changed) == 1 and changed[0]['status'] == 'changed' and changed[0]['severity'] == 'low'
    # Classification is bound to option identity, not a supplied concern label.
    row, = run(c2=(1, 1))
    row[4] = 'low'
    assert findings_of(data([row]))[0][0]['severity'] == 'medium'
    assert check()['severity'] == 'medium'  # reporting must not mutate the catalog


def test_sample_carries_the_real_s76_lab_baseline():
    import json
    from pathlib import Path
    data = json.loads((Path(__file__).resolve().parents[1] / 'docs/sample-results.json').read_text())
    # Lead lab run 2026-12-23 (proof 49): both options off, so no row, and the result carries a proof.
    assert data['results']['server']['S76'] == {'rows': []}
    assert data['lab_proofs']['S76']['check_id'] == 'S76'


def test_missing_s76_is_reported_as_incomplete_without_mutating_input():
    import copy
    from test_sqlhc import ReportTests
    from sqlhc.runner import render_markdown
    from sqlhc.html_report import render_html

    data = ReportTests()._clean()
    del data['results']['server']['S76']
    before = copy.deepcopy(data)
    for render in (render_markdown, render_html):
        text, counts, errors = render(data)
        assert errors == [('S76', 'not run: check not present in this result')]
        assert counts == {'high': 0, 'medium': 0, 'low': 0}
        assert 'INCOMPLETE' in text and 'S76' in text
        assert 'No findings. Nothing' not in text
        assert data == before


def test_ranges_come_from_each_row_and_options_do_not_match_lookalikes():
    assert run(c2=(2, 2)) == [r for r in run(c2=(2, 2)) if r[1] == 'unknown']
    row, = run(c2=(2, 2), metadata={C2: (0, 0, 2)})
    assert row[:5] == [C2, '2', '2', '0', 'medium']
    assert run(extra=[('c2 audit mode extra', 1, 1, 0, 0, 1)]) == []


load_tests = plain_tests(globals())  # for unittest; pytest finds the functions itself
