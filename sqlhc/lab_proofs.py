"""Lab proof freshness: hash each check's SQL, columns, raw result and lab files.

Offline change detection for a trusted lab host, not execution attestation.
A record is created only by `finalize`, after every registered assertion in a
lab run returned 0 and the sources still match the pre-run snapshot. Nothing
here backfills old samples: an absent record means "no fresh proof", never fresh.
"""
import hashlib
import json
from pathlib import Path

from .checks import SERVER_CHECKS, DB_CHECKS

CHECKS = {c['id']: c for c in SERVER_CHECKS + DB_CHECKS}

# Dedicated lab assertion per check; None = no assertion, so no proof is possible.
REGISTRY = {
    'S01': None, 'S02': None, 'S03': None, 'S04': None, 'S05': None,
    'S06': None, 'S07': None, 'S08': None, 'S09': None, 'S10': None,
    'S11': None, 'S12': None, 'S13': None, 'S14': None, 'S21': None,
    'S22': 'lab/assert-integrity.py', 'S23': 'lab/assert-integrity.py',
    'S24': None, 'S25': None,
    'S26': 'lab/assert-backup-quality.py', 'S27': 'lab/assert-backup-quality.py',
    'S29': 'lab/assert-certs.py', 'S31': None,
    'S32': 'lab/assert-alerts.py', 'S33': 'lab/assert-owner.py', 'S34': None,
    'S35': 'lab/assert-version.py', 'S36': 'lab/assert-ifi.py',
    'S37': 'lab/assert-maxdop.py', 'S38': 'lab/assert-tempdb.py',
    'S39': 'lab/assert-lpim.py', 'S40': 'lab/assert-ctfp.py',
    'S41': 'lab/assert-dbstate.py', 'S42': 'lab/assert-public.py',
    'S43': 'lab/assert-linked.py', 'S44': 'lab/assert-triggers.py',
    'S45': 'lab/assert-triggers.py', 'S46': 'lab/assert-audits.py', 'S47': None,
    'S48': 'lab/assert-growth.py', 'S49': 'lab/assert-proxies.py',
    'S50': 'lab/assert-contained.py', 'S51': 'lab/assert-dtrace.py',
    'S52': 'lab/assert-xdbchain.py', 'S53': 'lab/assert-startup.py',
    'S54': 'lab/assert-plancache.py', 'S55': 'lab/assert-bcdefault.py',
    'S56': 'lab/assert-legacyopts.py', 'S57': 'lab/assert-surface2.py',
    'S58': 'lab/assert-fillfactor.py', 'S59': 'lab/assert-durability.py',
    'S60': 'lab/assert-versioning.py', 'S61': 'lab/assert-cdc.py',
    'S62': 'lab/assert-asyncstats.py', 'S63': 'lab/assert-autostats.py',
    'S64': 'lab/assert-tuning.py', 'S65': 'lab/assert-bpt.py',
    'S66': 'lab/assert-minmem.py',
    'S67': 'lab/assert-useropts.py',
    'S68': 'lab/assert-datelang.py',
    'S69': 'lab/assert-loginacc.py',
    'S70': 'lab/assert-mediarepl.py',
    'S71': 'lab/assert-numaph.py',
    'S72': 'lab/assert-adr.py',
    'S73': 'lab/assert-polyexport.py',
    'S74': 'lab/assert-tempbackup.py',
    'S75': None,
    'S76': 'lab/assert-c2criteria.py',
    'S77': 'lab/assert-pqc.py', 'S78': 'lab/assert-pqc.py', 'S79': 'lab/assert-pqc.py',
    'D01': None, 'D02': None, 'D03': None, 'D04': None, 'D05': None, 'D06': None,
    'D07': 'lab/assert-security.py', 'D08': 'lab/assert-security.py',
    'D09': 'lab/assert-tlog.py', 'D10': 'lab/assert-tlog.py',
    'D11': 'lab/assert-qs.py', 'D12': 'lab/assert-stats.py',
    'D13': 'lab/assert-pqc.py',
}

# Every seed is shared: a sibling seed can change another check's output.
# Tests keep this list equal to the seeds run-lab.sh actually runs.
COMMON = (
    'lab/run-lab.sh', 'sql/grant-reader.sql', 'lab/workload.sql',
    'sqlhc/__init__.py', 'sqlhc/__main__.py', 'sqlhc/checks.py',
    'sqlhc/runner.py', 'sqlhc/redact.py', 'sqlhc/lab_proofs.py',
    'lab/seed-demo.sql', 'lab/seed-tlog.sql', 'lab/seed-qs.sql',
    'lab/seed-certs.sql', 'lab/seed-stats.sql', 'lab/seed-owner.sql',
    'lab/seed-alerts.sql', 'lab/seed-tempdb.sql', 'lab/seed-dbstate.sql',
    'lab/seed-public.sql', 'lab/seed-linked.sql', 'lab/seed-growth.sql',
    'lab/seed-proxies.sql', 'lab/seed-contained.sql', 'lab/seed-dtrace.sql',
    'lab/seed-xdbchain.sql', 'lab/seed-durability.sql', 'lab/seed-versioning.sql',
    'lab/seed-asyncstats.sql', 'lab/seed-autostats.sql', 'lab/seed-startup.sql',
    'lab/seed-workers.sql', 'lab/seed-dbmailxps.sql', 'lab/seed-fillfactor.sql',
    'lab/seed-tuning.sql', 'lab/seed-bpt.sql', 'lab/seed-minmem.sql',
    'lab/seed-useropts.sql',
    'lab/seed-datelang.sql',
    'lab/seed-loginacc.sql',
    'lab/seed-mediarepl.sql',
    'lab/seed-adr.sql',
    'lab/seed-polyexport.sql',
    'lab/seed-tempbackup.sql',
    'lab/seed-c2criteria.sql',
    'lab/seed-numaph.sql',
    'lab/seed-plancache.sql', 'lab/seed-triggers.sql', 'lab/seed-cdc.sql',
    'lab/seed-audits.sql',
)


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _json_sha(value):
    try:
        text = json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError('invalid binding value') from exc
    return _sha(text.encode('utf-8'))


def _covered():
    if set(REGISTRY) != set(CHECKS):
        raise ValueError('proof registry does not cover catalog')


def scoped_result(data, cid):
    """Exact result of one check in every scope; refuse errors and gaps."""
    check = CHECKS[cid]
    try:
        results = data['results']
        if cid.startswith('S'):
            scoped = {'server': results['server'][cid]}
        else:
            dbs = data['dbs']
            if (not isinstance(dbs, list) or not dbs or len(dbs) != len(set(dbs))
                    or set(dbs) != set(results['db'])):
                raise ValueError('incomplete database scopes')
            scoped = {db: results['db'][db][cid] for db in dbs}
    except (KeyError, TypeError) as exc:
        raise ValueError('missing check scopes') from exc
    for value in scoped.values():
        if (not isinstance(value, dict) or set(value) != {'rows'}
                or not isinstance(value['rows'], list)
                or any(not isinstance(row, list) or len(row) != len(check['cols'])
                       or any(not isinstance(cell, str) for cell in row)
                       for row in value['rows'])):
            raise ValueError('check result is not complete')
    return scoped


def bind(cid, result, root):
    """Record for one eligible check: SQL, columns, result and every lab file."""
    _covered()
    if REGISTRY.get(cid) is None:
        raise ValueError('check has no registered lab assertion')
    root = Path(root).resolve(strict=True)
    sources = {}
    for name in COMMON + (REGISTRY[cid],):
        path = root / name
        try:
            if not path.resolve(strict=True).is_relative_to(root) or not path.is_file():
                raise ValueError('dependency outside root or not a file')
            sources[name] = _sha(path.read_bytes())
        except OSError as exc:
            raise ValueError('missing dependency') from exc
    check = CHECKS[cid]
    return {'version': 1, 'check_id': cid,
            'sql_sha256': _sha(check['sql'].encode('utf-8')),
            'columns_sha256': _json_sha(check['cols']),
            'result_sha256': _json_sha(result), 'sources': sources}


def verify_sample(data, root):
    """Raise ValueError if any recorded proof is stale; return unproven check ids."""
    _covered()
    proofs = data.get('lab_proofs', {}) if isinstance(data, dict) else None
    if not isinstance(proofs, dict):
        raise ValueError('invalid proof map')
    for cid, record in proofs.items():
        if cid not in CHECKS:
            raise ValueError('unknown proof check')
        expected = bind(cid, scoped_result(data, cid), root)
        if not isinstance(record, dict) or _json_sha(record) != _json_sha(expected):
            raise ValueError('stale or malformed proof for ' + cid)
    return tuple(sorted(set(CHECKS) - set(proofs)))


def snapshot(root):
    """Fingerprint lab inputs before any seeding or collection."""
    return {cid: bind(cid, {'snapshot': True}, root)
            for cid in CHECKS if REGISTRY[cid] is not None}


def finalize(before, raw, root, passed):
    """Bind raw results only after every registered assertion returned 0."""
    expected = set(filter(None, REGISTRY.values()))
    if (not isinstance(passed, (list, tuple)) or len(passed) != len(set(passed))
            or set(passed) != expected):
        raise ValueError('missing or invalid successful assertions')
    if before != snapshot(root):
        raise ValueError('lab sources changed during run')
    if not isinstance(raw, dict) or 'lab_proofs' in raw:
        raise ValueError('expected unbound raw collection')
    scopes = {cid: scoped_result(raw, cid) for cid in CHECKS}  # all, not just eligible
    result = json.loads(json.dumps(raw))
    result['lab_proofs'] = {cid: bind(cid, scopes[cid], root)
                            for cid in CHECKS if REGISTRY[cid] is not None}
    return result


def _load(path):
    def pairs(items):
        if len({k for k, _ in items}) != len(items):
            raise ValueError('duplicate JSON key')
        return dict(items)

    def constant(_value):
        raise ValueError('nonfinite JSON')
    with open(path, encoding='utf-8') as stream:
        return json.load(stream, object_pairs_hook=pairs, parse_constant=constant)


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(description='Trusted lab host only.')
    sub = parser.add_subparsers(dest='action', required=True)
    sub.add_parser('snapshot').add_argument('output')
    fin = sub.add_parser('finalize')
    for name in ('snapshot', 'raw', 'output'):
        fin.add_argument(name)
    fin.add_argument('passed', nargs='*')
    args = parser.parse_args(argv)
    root = Path(__file__).resolve().parents[1]
    try:
        if args.action == 'snapshot':
            result = snapshot(root)
        else:
            result = finalize(_load(args.snapshot), _load(args.raw), root, args.passed)
        text = json.dumps(result, sort_keys=True, indent=2, allow_nan=False) + '\n'
        with open(args.output, 'x', encoding='utf-8') as stream:
            stream.write(text)
    except (OSError, ValueError, TypeError):
        parser.exit(1, 'FAIL: lab proof inputs invalid, changed, or output exists\n')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
