"""LAB ONLY: S77, S78, S79 and D13 as hc_reader on the SQL Server 2022 Linux lab.

S77 must report 2022 on Linux. S78 must list the collector's own encrypted connection; the
protocol values are printed, not judged. S79 must list the certificates of seed-certs.sql.
D13 must run in every database, with no rows in the databases that have no seeded key.
Windows banners, TDS 8.0 and asymmetric keys are tested offline only.
Usage: python3 lab/assert-pqc.py OUT_DIR/results.json
Exit 0 = matched; 1 = malformed input, error or mismatch.
"""
import json
import re
import sys

S77 = [['16', 'unknown', 'NOT POSSIBLE: SQL Server 2022 on Linux has no TLS 1.3']]
LAB_CERTS = ('LabTdeCert', 'LabBackupCert', 'LabSafeCert', 'LabUnusedCert')
EMPTY_DBS = ('DemoShop', 'CertTde', 'CertBak')


def _no_duplicate_keys(pairs):
    out = dict(pairs)
    if len(out) != len(pairs):
        raise ValueError('duplicate key')
    return out


def _reject_constant(name):
    raise ValueError(name)


def _rows(result, width):
    """The rows of one check result, or None when it is not a complete table of strings."""
    if not isinstance(result, dict) or set(result) != {'rows'} or not isinstance(result['rows'], list):
        return None
    for row in result['rows']:
        if not isinstance(row, list) or len(row) != width or not all(isinstance(v, str) for v in row):
            return None
    return result['rows']


def judge(data):
    """Return the reason for a failure, or None."""
    server, per_db, dbs = data['results']['server'], data['results']['db'], data['dbs']
    if _rows(server.get('S77'), 3) != S77:
        return 'S77 did not report SQL Server 2022 on Linux'
    conns = _rows(server.get('S78'), 4)
    if not conns or not all(re.fullmatch(r'0x[0-9A-F]{8}', r[0]) and r[1] in ('TRUE', 'FALSE') and r[2]
                            and re.fullmatch(r'[1-9][0-9]*', r[3]) for r in conns):
        return 'S78 has no rows, or a row with an unexpected value'
    if not any(r[1] == 'TRUE' for r in conns):
        return 'S78 lists no encrypted connection'
    keys = _rows(server.get('S79'), 4)
    if keys is None:
        return 'S79 missing, errored or malformed'
    if any(r[1].startswith('##') for r in keys):
        return 'S79 lists a system object'
    if any(r[0] == 'certificate' and r[2] != 'not shown by the catalog' for r in keys):
        return 'S79 shows an algorithm for a certificate'
    if not set(LAB_CERTS) <= {r[1] for r in keys if r[0] == 'certificate'}:
        return 'S79 does not list every seeded certificate'
    if not dbs or not set(EMPTY_DBS) <= set(dbs):
        return 'a seeded database was not checked'
    for db in dbs:
        rows = _rows(per_db.get(db, {}).get('D13'), 4)
        if rows is None:
            return 'D13 missing, errored or malformed in a database'
        if db in EMPTY_DBS and rows:
            return 'D13 lists a key in a database that has none'
    print('S78 protocol_version values: ' + ', '.join(sorted({r[0] for r in conns})))
    return None


def main(path):
    try:
        with open(path, encoding='utf-8') as f:
            data = json.load(f, object_pairs_hook=_no_duplicate_keys, parse_constant=_reject_constant)
        why = judge(data)
    except (OSError, ValueError, RecursionError, KeyError, TypeError, AttributeError):
        why = 'cannot read the results JSON'
    if why:
        print('FAIL: ' + why)
        return 1
    print('proof: hc_reader ran S77, S78, S79 and D13; Windows banners, TDS 8.0 and asymmetric keys are offline only')
    return 0


if __name__ == '__main__':
    if len(sys.argv) != 2:
        print('FAIL: expected a results.json path')
        sys.exit(1)
    sys.exit(main(sys.argv[1]))
