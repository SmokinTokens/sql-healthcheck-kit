"""Offline tests for the post-quantum context checks (S77, S78, S79, D13).

The shipped SQL text runs on SQLite with small stand-ins for the T-SQL functions.
That tests the rules, not SQL Server execution.
"""
import copy
import re
import sqlite3
import unittest
from contextlib import closing

from kit_docs import kit_docs
from sqlhc.checks import DB_CHECKS, SERVER_CHECKS
from sqlhc.html_report import render_html
from sqlhc.runner import SEP, findings_of, guard, render_markdown, run_check
from sqlhc.summary import IMPACT

NEW = ('S77', 'S78', 'S79', 'D13')
OVERCLAIM = re.compile(r'\b(safe|ready|compliant)\b', re.I)
LINUX = ('Microsoft SQL Server 2022 (RTM) - 16.0.1000.6 (X64) \n\tOct  8 2022 \n\t'
         'Developer Edition (64-bit) on Linux (Ubuntu 22.04 LTS) <X64>')
WINDOWS = ('Microsoft SQL Server 2022 (RTM) - 16.0.1000.6 (X64) \n\tOct  8 2022 \n\t'
           'Developer Edition (64-bit) on Windows Server 2022 Standard 10.0 <X64> (Build %s: ) (Hypervisor)\n')


def chk(cid):
    return next((c for c in SERVER_CHECKS + DB_CHECKS if c['id'] == cid), None)


def _charindex(needle, hay, start=1):
    if needle is None or hay is None or start is None:
        return None
    return hay.lower().find(needle.lower(), max(start, 1) - 1) + 1


def _substring(text, start, length):
    if text is None or start is None or length is None:
        return None
    assert length >= 0, 'SQL Server refuses a negative SUBSTRING length'
    return text[start - 1:start - 1 + length]


def _try_int(text):
    if text is None:
        return None
    if not text.strip():
        return 0  # TRY_CAST('' AS int) is 0 in T-SQL
    return int(text) if re.fullmatch(r'\s*[+-]?\d{1,9}\s*', text) else None


def to_sqlite(sql):
    """Drop the N prefix of T-SQL literals (not an N that ends a word) and rename ISNULL."""
    return re.sub(r"(?<![A-Za-z])N'", "'", sql).replace('ISNULL(', 'IFNULL(')


def s77(edition, major, banner):
    """Run the shipped S77 expressions on one set of server properties."""
    sql = chk('S77')['sql']
    head = re.match(r'SELECT (.*?)\nFROM \(SELECT', sql, re.S).group(1)
    start = re.search(r'CROSS APPLY \(SELECT (.*) AS s\) p', sql).group(1)
    build = re.search(r'CROSS APPLY \(SELECT TRY_CAST\((.*) AS int\) AS build\) b', sql).group(1)
    query = (f'WITH o AS (SELECT ? AS edition, ? AS major, ? AS banner), p AS (SELECT {start} AS s FROM o), '
             f'b AS (SELECT TRY_INT({build}) AS build FROM o, p) SELECT {head} FROM o, p, b')
    with closing(sqlite3.connect(':memory:')) as con:
        con.create_function('CHARINDEX', -1, _charindex)
        con.create_function('SUBSTRING', 3, _substring)
        con.create_function('TRY_INT', 1, _try_int)
        rows = con.execute(to_sqlite(query), (edition, major, banner)).fetchall()
    assert len(rows) == 1
    return rows[0]


class CatalogTests(unittest.TestCase):
    def test_checks_exist_as_context_only_and_pass_the_guard(self):
        self.assertEqual([c['id'] for c in SERVER_CHECKS][-3:], ['S77', 'S78', 'S79'])
        self.assertEqual(DB_CHECKS[-1]['id'], 'D13')
        for cid in NEW:
            self.assertEqual(chk(cid)['severity'], 'info', cid)
            guard(chk(cid)['sql'])

    def test_no_text_overclaims(self):
        for cid in NEW:
            c = chk(cid)
            for text in (c['title'], c['sql'], c['note'], ' '.join(c['cols']), IMPACT[cid]):
                self.assertNotRegex(text, OVERCLAIM, cid)


class S77Tests(unittest.TestCase):
    def test_older_than_2022_is_not_possible(self):
        for major in (13, 14, 15):
            for banner in (LINUX, WINDOWS % 20348, None):
                self.assertEqual(s77(3, major, banner)[2],
                                 'NOT POSSIBLE: SQL Server older than 2022 has no TLS 1.3')

    def test_2022_on_linux_is_not_possible(self):
        self.assertEqual(s77(3, 16, LINUX),
                         ('16', 'unknown', 'NOT POSSIBLE: SQL Server 2022 on Linux has no TLS 1.3'))

    def test_later_linux_is_unknown(self):
        self.assertEqual(s77(3, 17, LINUX)[2], 'UNKNOWN: Linux TLS library settings are not visible')

    def test_missing_or_unassessed_edition_or_version_is_unknown(self):
        cases = [(e, m) for e in (None, 1, 5, 6, 8, 9, 11, 12) for m in (12, 16, None)]
        cases += [(e, None) for e in (2, 3, 4)]
        for edition, major in cases:
            for banner in (LINUX, WINDOWS % 20348, None):
                self.assertEqual(s77(edition, major, banner)[2], 'UNKNOWN: edition or version not assessed',
                                 (edition, major))

    def test_windows_build_never_gives_not_possible(self):
        banners = [WINDOWS % b for b in (14393, 17763, 20348, 26100, 19045, 0, -1, '', 'x', '99999999999')]
        banners += ['on Windows (Build 20348', 'no platform text', '', None]
        for major in (16, 17):
            for banner in banners:
                self.assertTrue(s77(3, major, banner)[2].startswith('UNKNOWN: '), (major, banner))

    def test_old_windows_server_build_asks_to_confirm_the_host(self):
        for build in (14393, 17763, 20348):
            self.assertEqual(s77(2, 16, WINDOWS % build), (
                '16', str(build),
                'UNKNOWN: reported Windows Server build has no hybrid groups, confirm the OS on the host'))
        self.assertEqual(s77(2, 16, WINDOWS % 26100)[1:], (
            '26100', 'UNKNOWN: update level, enabled groups and negotiated group are not visible'))


class InventoryTests(unittest.TestCase):
    def test_connections_are_grouped_with_the_raw_version_value(self):
        sql = chk('S78')['sql']
        raw = 'CONVERT(varchar(10), CONVERT(binary(4), protocol_version), 1)'
        self.assertIn(raw, sql)
        with closing(sqlite3.connect(':memory:')) as con:
            con.execute("ATTACH DATABASE ':memory:' AS sys")
            con.execute('CREATE TABLE sys.dm_exec_connections (protocol_version INTEGER, encrypt_option TEXT, '
                        'net_transport TEXT, protocol_type TEXT)')
            con.executemany('INSERT INTO sys.dm_exec_connections VALUES (?, ?, ?, ?)', [
                (0x74000004, 'TRUE', 'TCP', 'TSQL'), (0x74000004, 'TRUE', 'TCP', 'TSQL'),
                (0x74000004, 'FALSE', 'TCP', 'TSQL'), (1, 'TRUE', 'TCP', 'Database Mirroring')])
            con.create_function('HEXVER', 1, lambda v: '0x%08X' % v)
            rows = con.execute(sql.replace(raw, 'HEXVER(protocol_version)')).fetchall()
        self.assertEqual(sorted(rows), [('0x74000004', 'FALSE', 'TCP', 1), ('0x74000004', 'TRUE', 'TCP', 2)])

    def test_keys_and_certificates_are_listed_without_system_objects(self):
        self.assertEqual(chk('S79')['sql'], chk('D13')['sql'].replace('DB_NAME()', "N'master'"))
        self.assertNotEqual(chk('S79')['sql'], chk('D13')['sql'])
        self.assertEqual(chk('D13')['cols'], ['object', 'name', 'algorithm', 'key_length'])
        rows = inventory(1, certs=[('AppCert', 2048), ('##MS_PolicySigningCertificate##', 1024)],
                         keys=[('AppKey', 'RSA_4096', 4096), ('OddKey', None, 2048),
                               ('##MS_X##', 'RSA_2048', 2048)])
        self.assertEqual(sorted(rows), [
            ['asymmetric key', 'AppKey', 'RSA_4096', '4096'], ['asymmetric key', 'OddKey', 'unknown', '2048'],
            ['certificate', 'AppCert', 'not shown by the catalog', '2048']])

    def test_without_view_definition_the_inventory_is_not_judged(self):
        for right in (0, None):
            for certs in ([], [('AppCert', 2048)]):
                rows = inventory(right, certs=certs, keys=[])
                self.assertIn(['unknown', 'unknown', 'unknown', '0'], rows, (right, certs))
                for cid in ('S79', 'D13'):
                    got = run_check(FakeConn(inventory(right, certs, [], cid)), chk(cid), 'master')
                    self.assertEqual(got, {'error': chk(cid)['unjudged']['error']})
                    self.assertIn('VIEW DEFINITION', got['error'])
        self.assertEqual(run_check(FakeConn(inventory(1, [], [])), chk('S79'), 'master'), {'rows': []})


def inventory(view_definition, certs, keys, cid='S79'):
    """Run the shipped S79 or D13 query; view_definition is what HAS_PERMS_BY_NAME answers."""
    database = {'S79': 'master', 'D13': 'Shop'}[cid]
    with closing(sqlite3.connect(':memory:')) as con:
        con.execute("ATTACH DATABASE ':memory:' AS sys")
        con.execute('CREATE TABLE sys.certificates (name TEXT, key_length INTEGER)')
        con.execute('CREATE TABLE sys.asymmetric_keys (name TEXT, algorithm_desc TEXT, key_length INTEGER)')
        con.executemany('INSERT INTO sys.certificates VALUES (?, ?)', certs)
        con.executemany('INSERT INTO sys.asymmetric_keys VALUES (?, ?, ?)', keys)
        con.create_function('DB_NAME', 0, lambda: 'Shop')
        con.create_function('HAS_PERMS_BY_NAME', 3, lambda name, kind, perm: view_definition
                            if (name, kind, perm) == (database, 'DATABASE', 'VIEW DEFINITION') else 1)
        return [[str(v) for v in row] for row in con.execute(to_sqlite(chk(cid)['sql'])).fetchall()]


class FakeConn:
    def __init__(self, rows):
        self.rows = rows

    def query(self, sql, db='master'):
        lines = ''.join(SEP.join(r) + '\n' for r in self.rows)
        return 0, lines + f'({len(self.rows)} rows affected)\n', ''


def data():
    server = {c['id']: {'rows': []} for c in SERVER_CHECKS}
    server['S77'] = {'rows': [['16', 'unknown', 'NOT POSSIBLE: SQL Server 2022 on Linux has no TLS 1.3']]}
    server['S78'] = {'rows': [['0x74000004', 'TRUE', 'TCP', '3']]}
    server['S79'] = {'rows': [['certificate', 'MasterCert', 'not shown by the catalog', '2048']]}
    db = {c['id']: {'rows': []} for c in DB_CHECKS}
    db['D13'] = {'rows': [['asymmetric key', 'Shop<Key>', 'RSA_2048', '2048']]}
    return {'started': '2026-01-01T00:00:00', 'secs': 1.0, 'probe': {}, 'powerful': [], 'dbs': ['Shop'],
            'skipped_dbs': [], 'results': {'server': server, 'db': {'Shop': db}}, 'full_query_text': False}


class ReportTests(unittest.TestCase):
    def test_both_reports_show_the_context_and_raise_no_finding(self):
        d = data()
        self.assertEqual(findings_of(d), [])
        md = render_markdown(d)[0].split('## Context (no action implied)', 1)[1]
        page = render_html(d)[0].split('<h2>Context (no action implied)</h2>', 1)[1]
        for text in (md, page):
            for part in ('S77', 'S78', 'S79', 'D13', '0x74000004', 'MasterCert', 'asymmetric key', 'NOT POSSIBLE',
                         'is not post-quantum', 'Do not drop or replace'):
                self.assertIn(part, text)
        self.assertNotIn('Shop<Key>', md + page)

    def test_a_failed_check_shows_as_not_run(self):
        d = data()
        d['results']['server']['S77'] = {'error': 'Msg 297, denied'}
        d['results']['db']['Shop']['D13'] = {'error': 'Msg 229, denied'}
        for render in (render_markdown, render_html):
            text, _, errors = render(d)
            self.assertEqual([e[0] for e in errors], ['S77', 'Shop/D13'])
            self.assertEqual(text.count('Not available: '), 2)

    def test_an_older_result_renders_as_incomplete(self):
        d = data()
        for cid in ('S77', 'S78', 'S79'):
            del d['results']['server'][cid]
        del d['results']['db']['Shop']['D13']
        before = copy.deepcopy(d)
        for render in (render_markdown, render_html):
            text, _, errors = render(d)
            self.assertEqual([e[0] for e in errors], ['S77', 'S78', 'S79', 'Shop/D13'])
            self.assertIn('INCOMPLETE', text)
        self.assertEqual(d, before)

    def test_missing_or_failed_file_sizes_still_render(self):
        for stored in (None, {'error': 'Msg 229, denied <x>'}):
            d = data()
            del d['results']['db']['Shop']['D06']
            if stored:
                d['results']['db']['Shop']['D06'] = stored
            for render in (render_markdown, render_html):
                with self.subTest(stored=stored, render=render.__name__):
                    text, _, errors = render(d)
                    self.assertEqual([e[0] for e in errors], ['Shop/D06'])
                    self.assertEqual(text.count('Not available: '), 1)
                    self.assertIn('INCOMPLETE', text)

    def test_any_single_missing_database_check_still_renders(self):
        for c in DB_CHECKS:
            d = data()
            del d['results']['db']['Shop'][c['id']]
            for render in (render_markdown, render_html):
                with self.subTest(check=c['id'], render=render.__name__):
                    self.assertEqual([e[0] for e in render(d)[2]], [f"Shop/{c['id']}"])


class DocsTests(unittest.TestCase):
    def test_docs_state_the_limits(self):
        docs = re.sub(r'\s+', ' ', kit_docs())
        n = len(SERVER_CHECKS) + len(DB_CHECKS)
        self.assertEqual(n, 84)
        for phrase in (f'{n} single `SELECT` checks', f'[See all {n} checks]', '| S77 |', '| S78 |',
                       '| S79 |', '| D13 |', 'never says a server is quantum-safe',
                       'RSA of any length is not post-quantum'):
            self.assertIn(phrase, docs)


if __name__ == '__main__':
    unittest.main()
