"""Offline relational controls; not SQL Server execution or persisted-event proof."""
import sqlite3
import unittest
from contextlib import closing
from sqlhc.checks import SERVER_CHECKS
from sqlhc.runner import guard


def check():
    return next((c for c in SERVER_CHECKS if c['id'] == 'S46'), None)


class AuditTests(unittest.TestCase):
    def test_missing_audits(self):
        self.assertIsNotNone(check(), 'S46 missing')
        self.assertEqual(run(), [
            ['logins', '0', '(all audits)', 'none', 'n/a', 'no started unfiltered audit with enabled FAILED_LOGIN_GROUP specification'],
            ['server', '0', '(all audits)', 'none', 'n/a', 'no started server audit'],
        ])


    def test_registration(self):
        from sqlhc.compare import KEY_COLS
        from sqlhc.summary import IMPACT
        self.assertEqual(KEY_COLS.get('S46'), ['scope', 'audit_id'])
        self.assertIn('S46', IMPACT)
        guard(check()['sql'])

    def test_complete_capture_metadata(self):
        self.assertEqual(run([(1, 'a', 'g', 1, None, 'CONTINUE')], [(1, 'STARTED')],
                             [(2, 'g', 1)], [(2, 'FAILED_LOGIN_GROUP')]), [])

    def test_filtered_disabled_wrong_group_and_wrong_guid_not_coverage(self):
        for predicate, enabled, group, guid in [('x', 1, 'FAILED_LOGIN_GROUP', 'g'),
                                               (None, 0, 'FAILED_LOGIN_GROUP', 'g'),
                                               (None, 1, 'SUCCESSFUL_LOGIN_GROUP', 'g'),
                                               (None, 1, 'FAILED_LOGIN_GROUP', 'other')]:
            with self.subTest(predicate=predicate, enabled=enabled, group=group, guid=guid):
                rows = run([(1, 'a', 'g', 1, predicate, 'CONTINUE')], [(1, 'STARTED')],
                           [(2, guid, enabled)], [(2, group)])
                self.assertEqual([r[0] for r in rows], ['logins'])

    def test_enabled_failed_or_missing_runtime(self):
        for status in ('NOT_STARTED', 'RUNTIME_FAIL', 'TARGET_CREATION_FAILED', 'SHUTTING_DOWN', None):
            with self.subTest(status=status):
                rows = run([(1, 'a', 'g', 1, None, 'CONTINUE')], [] if status is None else [(1, status)])
                self.assertEqual(rows[0], ['audit', '1', 'a', status or 'unknown', 'CONTINUE',
                                           'enabled audit is not STARTED'])
                self.assertEqual([r[0] for r in rows], ['audit', 'logins', 'server'])

    def test_disabled_not_counted_even_if_stale_started(self):
        rows = run([(1, 'off', 'g', 0, None, 'CONTINUE')], [(1, 'STARTED')],
                   [(2, 'g', 1)], [(2, 'FAILED_LOGIN_GROUP')])
        self.assertEqual([r[0] for r in rows], ['logins', 'server'])

    def test_failure_not_hidden_by_other_healthy_audit(self):
        rows = run([(1, 'a', 'g', 1, None, 'CONTINUE'), (3, 'bad', 'h', 1, None, 'FAIL_OPERATION')],
                   [(1, 'STARTED'), (3, 'RUNTIME_FAIL')], [(2, 'g', 1)], [(2, 'FAILED_LOGIN_GROUP')])
        self.assertEqual(rows, [['audit', '3', 'bad', 'RUNTIME_FAIL', 'FAIL_OPERATION', 'enabled audit is not STARTED']])

    def test_duplicate_details_do_not_duplicate_findings(self):
        self.assertEqual(run([(1, 'a', 'g', 1, None, 'CONTINUE')], [(1, 'STARTED')],
                             [(2, 'g', 1)], [(2, 'FAILED_LOGIN_GROUP')]*2), [])


    def test_visibility_is_unknown(self):
        rows = run(perms=0)
        self.assertEqual(rows[-1], ['visibility', 'unknown', '(all audits)', 'unknown', 'unknown',
                                    'audit metadata visibility is unverified'])

    def test_runner_error_and_compare_unknown(self):
        from sqlhc.runner import SEP, run_check
        from sqlhc.compare import compare

        class Conn:
            def query(self, sql, db):
                return 0, ''.join(SEP.join(r)+'\n' for r in run(perms=0)), ''

        error = run_check(Conn(), check(), 'master')
        self.assertIn('error', error)
        row = ['audit', '1', 'fixture', 'RUNTIME_FAIL', 'CONTINUE', 'enabled audit is not STARTED']
        def result(value):
            return {'tool': 'sqlhc', 'version': 'x', 'server': 'lab', 'dbs': [], 'skipped_dbs': [],
                    'results': {'server': {'S46': value}, 'db': {}}}
        def states(a, b):
            return [x['status'] for x in compare(result(a), result(b))['items'] if x['check'] == 'S46']
        self.assertEqual(states({'rows': [row]}, error), ['unknown'])
        self.assertEqual(states(error, {'rows': [row]}), ['unknown'])
        self.assertEqual(states({'rows': [row]}, {'rows': []}), ['fixed'])
        renamed = list(row)
        renamed[2] = 'renamed'
        self.assertEqual(states({'rows': [row]}, {'rows': [renamed]}), ['changed'])

    def test_advice_and_no_file_read(self):
        sql = check()['sql'].lower()
        for forbidden in ('fn_get_audit_file', 'audit_file_path', 'xp_readerrorlog', 'sys.fn_get_audit_file'):
            self.assertNotIn(forbidden, sql)
        for phrase in ('not proof', 'Do not switch', 'CONTINUE', 'approved change window',
                       'history of the last file failure', 'never reads predicate text'):
            self.assertIn(phrase, check()['fix'])


def run(audits=(), statuses=(), specs=(), details=(), perms=1):
    with closing(sqlite3.connect(':memory:')) as con:
        con.execute("ATTACH DATABASE ':memory:' AS sys")
        con.execute('CREATE TABLE sys.server_audits (audit_id INTEGER, name TEXT, audit_guid TEXT, is_state_enabled INTEGER, predicate TEXT, on_failure_desc TEXT)')
        con.execute('CREATE TABLE sys.dm_server_audit_status (audit_id INTEGER, status_desc TEXT)')
        con.execute('CREATE TABLE sys.server_audit_specifications (server_specification_id INTEGER, audit_guid TEXT, is_state_enabled INTEGER)')
        con.execute('CREATE TABLE sys.server_audit_specification_details (server_specification_id INTEGER, audit_action_name TEXT)')
        con.executemany('INSERT INTO sys.server_audits VALUES (?,?,?,?,?,?)', audits)
        con.executemany('INSERT INTO sys.dm_server_audit_status VALUES (?,?)', statuses)
        con.executemany('INSERT INTO sys.server_audit_specifications VALUES (?,?,?)', specs)
        con.executemany('INSERT INTO sys.server_audit_specification_details VALUES (?,?)', details)
        con.create_function('HAS_PERMS_BY_NAME', 3, lambda a, b, p: perms)
        con.create_function('CONCAT', 2, lambda a, b: str(a)+str(b))
        return [list(r) for r in con.execute(check()['sql'])]


class S46SampleTests(unittest.TestCase):
    def test_sample_has_real_s46_result(self):
        # Lab run 2026-12-05: after the seeded file audit with a failed-login specification, no S46 rows.
        import json
        import os
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, "docs", "sample-results.json"), encoding="utf-8") as f:
            s46 = json.load(f)["results"]["server"]["S46"]
        self.assertNotIn("error", s46)
        self.assertEqual(s46["rows"], [])
