"""Synthetic relational and report controls; not SQL Server execution evidence."""
import sqlite3
import unittest
from contextlib import closing

from sqlhc.checks import SERVER_CHECKS
from sqlhc.runner import SEP, run_check, render_markdown
from sqlhc.html_report import render_html
import test_sqlhc as reports

CHECKS = {c['id']: c for c in SERVER_CHECKS}
TEMP = 'tempdb metadata memory-optimized'
BACK = 'backup compression algorithm'
CC = 'common criteria compliance enabled'
C2 = 'c2 audit mode'


class Conn:
    def __init__(self, rows):
        self.rows = rows

    def query(self, sql, db):
        return 0, '\n'.join(SEP.join(r) for r in self.rows) + f'\n\n({len(self.rows)} rows affected)\n', ''


def config(cid, rows, edition=4, version='17.0.4025.3'):
    with closing(sqlite3.connect(':memory:')) as con:
        con.create_function('SERVERPROPERTY', 1, lambda p: {
            'EngineEdition': edition, 'ProductVersion': version,
            'ProductMajorVersion': (version or '').split('.')[0] or None}.get(p))
        con.execute("ATTACH DATABASE ':memory:' AS sys")
        con.execute('CREATE TABLE sys.configurations (name TEXT, value INTEGER, value_in_use INTEGER, '
                    'is_dynamic INTEGER, minimum INTEGER, maximum INTEGER)')
        con.executemany('INSERT INTO sys.configurations VALUES (?, ?, ?, ?, ?, ?)', rows)
        return [[str(v) for v in row] for row in con.execute(CHECKS[cid]['sql'])]


def result(cid, rows):
    return run_check(Conn(rows), CHECKS[cid], 'master')


class SettingGapTests(unittest.TestCase):
    def test_express_missing_tempdb_keeps_backup_advisory_and_gap(self):
        r = result('S74', config('S74', [(BACK, 3, 3, 1, 0, 3)]))
        self.assertIn('not in this edition', r['error'])
        self.assertIn(TEMP, r['error'])
        self.assertNotIn('this login cannot', r['error'])
        self.assertEqual([row[0] for row in r['rows']], [BACK])

    def test_express_missing_common_criteria_keeps_c2_and_gap(self):
        r = result('S76', config('S76', [(C2, 1, 1, 0, 0, 1)]))
        self.assertIn('not in this edition', r['error'])
        self.assertIn(CC, r['error'])
        self.assertEqual([row[0] for row in r['rows']], [C2])

    def test_default_present_option_does_not_erase_edition_gap(self):
        for cid, opt, dyn, hi in [('S74', BACK, 1, 3), ('S76', C2, 0, 1)]:
            r = result(cid, config(cid, [(opt, 0, 0, dyn, 0, hi)]))
            self.assertTrue(r['error'])
            self.assertIn('not in this edition', r['error'])
            self.assertEqual(r['rows'], [])

    def test_no_edition_inference_on_unmeasured_builds_or_editions(self):
        for cid, opt, dyn, hi in [('S74', BACK, 1, 3), ('S76', C2, 0, 1)]:
            for ee, ver in [(3, '17.0.4025.3'), (None, '17.0.4025.3'),
                            (4, '16.0.4305.1'), (4, '17.0.4025.4'), (4, None)]:
                r = result(cid, config(cid, [(opt, 0, 0, dyn, 0, hi)], ee, ver))
                self.assertTrue(r['error'])
                self.assertNotIn('not in this edition', r['error'])
                self.assertNotIn('this login cannot', r['error'])

    def test_express_bad_present_rows_stay_unknown(self):
        for cid, missing, opt, dyn, hi in [('S74', TEMP, BACK, 1, 3), ('S76', CC, C2, 0, 1)]:
            for bad in [(missing, None, None, 0, 0, 1), (missing, 0, 0, 2, 0, 1)]:
                r = result(cid, config(cid, [(opt, 0, 0, dyn, 0, hi), bad]))
                self.assertIn('unknown', r['error'])
                self.assertNotIn('not in this edition', r['error'])

    def test_closed_database_is_named_and_not_a_login_fault(self):
        with closing(sqlite3.connect(':memory:')) as con:
            con.create_function('CONCAT', -1, lambda *a: ''.join('' if v is None else str(v) for v in a))
            con.execute("ATTACH DATABASE ':memory:' AS sys")
            con.execute('CREATE TABLE sys.databases (name TEXT, database_id INTEGER, state INTEGER, '
                        'source_database_id INTEGER, delayed_durability INTEGER, '
                        'target_recovery_time_in_seconds INTEGER, is_auto_close_on INTEGER)')
            con.execute('CREATE TABLE sys.master_files (database_id INTEGER)')
            con.executemany('INSERT INTO sys.databases VALUES (?, ?, ?, ?, ?, ?, ?)',
                            [('ClosedFixture', 5, 0, None, None, None, 1),
                             ('UnknownFixture', 6, 0, None, None, 60, 0),
                             ('ForcedFixture', 7, 0, None, 2, 60, 0)])
            rows = [[str(v) for v in row] for row in con.execute(CHECKS['S59']['sql'])]
        r = result('S59', rows)
        self.assertIn('ClosedFixture', r['error'])
        self.assertIn('AUTO_CLOSE', r['error'])
        self.assertIn('UnknownFixture', r['error'])
        self.assertNotIn('this login cannot', r['error'])
        self.assertEqual([row[0] for row in r['rows']], ['ForcedFixture'])
        data = reports.ReportTests()._clean()
        data['results']['server']['S59'] = r
        for text in (render_markdown(data)[0], render_html(data)[0]):
            self.assertIn('ClosedFixture', text)
            self.assertIn('AUTO', text)

    def test_parser_gap_does_not_turn_edition_marker_into_a_finding(self):
        rows = config('S74', [(BACK, 3, 3, 1, 0, 3)])

        class BadLineConn:
            def query(self, sql, db):
                out = '\n'.join(SEP.join(r) for r in rows)
                return 0, out + f'\nmalformed\n\n({len(rows) + 1} rows affected)\n', ''

        got = run_check(BadLineConn(), CHECKS['S74'], 'master')
        self.assertIn('could not be parsed', got['error'])
        self.assertIn('not in this edition', got['error'])
        self.assertEqual([r[0] for r in got['rows']], [BACK])

    def test_express_duplicate_is_not_edition_absence(self):
        for cid, opt, other, dyn, hi in [('S74', TEMP, BACK, 1, 3), ('S76', CC, C2, 0, 1)]:
            r = result(cid, config(cid, [(other, 0, 0, dyn, 0, hi),
                                        (opt, 0, 0, 0, 0, 1), (opt, 0, 0, 0, 0, 1)]))
            self.assertIn('unknown', r['error'])
            self.assertNotIn('not in this edition', r['error'])

    def test_ambiguous_option_never_becomes_a_finding_but_healthy_peer_survives(self):
        pairs = [('S74', TEMP, BACK, 0, 1, 1, 3), ('S74', BACK, TEMP, 1, 3, 0, 1),
                 ('S76', C2, CC, 0, 1, 0, 1), ('S76', CC, C2, 0, 1, 0, 1)]
        for cid, opt, peer, dyn, hi, pdyn, phi in pairs:
            for second in [(opt, 0, 0, dyn, 0, hi), (opt, None, None, dyn, 0, hi)]:
                rows = config(cid, [(peer, 1, 1, pdyn, 0, phi),
                                    (opt, 1, 1, dyn, 0, hi), second])
                got = result(cid, rows)
                self.assertTrue(got['error'])
                self.assertEqual([r[0] for r in got['rows']], [peer])

    def test_other_metadata_gaps_do_not_diagnose_login_rights(self):
        for c in SERVER_CHECKS:
            if c.get('unjudged') and ('sys.configurations' in c['sql'] or
                                     ('sys.databases' in c['sql'] and c['id'] >= 'S50')):
                self.assertNotIn('this login cannot read', c['unjudged']['error'], c['id'])

    def test_hidden_coverage_still_names_the_needed_rights(self):
        # Neutral about the cause, but a login that really cannot see a database must learn what it needs.
        found = [c for c in SERVER_CHECKS if c.get('unjudged') and 'not visible to this login' in c['sql']]
        self.assertLessEqual({'S50', 'S52', 'S53', 'S59', 'S60', 'S61', 'S62', 'S63'}, {c['id'] for c in found})
        for c in found:
            self.assertIn('VIEW ANY DEFINITION', c['unjudged']['error'], c['id'])


if __name__ == '__main__':
    unittest.main()
