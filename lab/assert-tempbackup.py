"""LAB ONLY: proof 48 compares every S74 column with a prediction from sa's own catalog read.

seed-tempbackup.sql must leave tempdb metadata configured 1, in use 0, static (no restart).
Backup compression algorithm stays as found, equal configured/in-use baseline 0 or 1; never set QAT
on an unsupported platform. Listed nonbaseline algorithms, algorithm pending and not-judged branches
are offline only until separately exercised. No claim of compression, feature use or performance.
Usage: python3 lab/assert-tempbackup.py OUT_DIR/results.json SA_READ
SA_READ: O|<name>|<in_use>|<configured>|<is_dynamic>|<minimum>|<maximum>; items then E;
Exit 0 = exact fixture agreement; 1 = malformed, errored, wrong fixture or disagreement.
"""
import json
import math
import re
import sys

TEMP = 'tempdb metadata memory-optimized'
BACK = 'backup compression algorithm'
NAMES = (TEMP, BACK)
COLS = ['option', 'value_in_use', 'configured', 'in_use_detail', 'configured_detail', 'pending', 'note']
WIDTH = len(COLS)
PENDING_NONE = 'none'
PENDING_RECONFIGURE = 'configured value waits for RECONFIGURE'
PENDING_RESTART = 'configured value waits for a service restart (static option)'
TEMP_NOTE = ('memory-optimized tempdb metadata can reduce metadata latch contention; review memory consumption '
             'and feature limits with the owner; may be deliberate; configured on is not proof it is in use')
BACK_NOTE = ('algorithm selection advisory only: 1 is default MS_XPRESS, 0 is no explicit algorithm selection; '
             'this does not prove whether backups use compression or which algorithm a backup used; may be '
             'deliberate; monitor workload and test restore compatibility before changing')
UNKNOWN_ROW = ['(sys.configurations)'] + ['unknown'] * 5 + [
    'unknown: tempdb metadata memory-optimized or backup compression algorithm has no single valid '
    'sys.configurations row (NULL, outside its own minimum/maximum, or is_dynamic not 0 or 1)']
OFFLINE = 'not-judged, nonbaseline algorithms and algorithm pending branches are offline only in this run'
_INT = re.compile(r'(0|[1-9][0-9]{0,9})\Z')


def _reject_constant(name):
    raise ValueError(name)


def _finite_float(text):
    value = float(text)
    if not math.isfinite(value):
        raise ValueError('nonfinite')
    return value


def _no_duplicate_keys(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError('duplicate key')
        out[key] = value
    return out


def _int(text):
    if not _INT.fullmatch(text):
        return None
    value = int(text)
    return value if value < 2**31 else None


def parse_sa(text):
    if not isinstance(text, str) or not text.endswith('E;'):
        return None
    body = text[:-2]
    if body and not body.endswith(';'):
        return None
    opts = {}
    for item in (body[:-1].split(';') if body else []):
        parts = item.split('|')
        if len(parts) != 7 or parts[0] != 'O' or parts[1] not in NAMES or parts[1] in opts:
            return None
        values = [_int(p) for p in parts[2:]]
        if any(v is None for v in values) or parts[4] not in ('0', '1'):
            return None
        opts[parts[1]] = tuple(values)
    return opts


def detail(name, value):
    if name == TEMP:
        return 'off' if value == 0 else 'on'
    return {0: 'MS_XPRESS baseline (0: no explicit algorithm selection)',
            1: 'MS_XPRESS (default algorithm)', 2: 'Intel QAT (QAT_DEFLATE)',
            3: 'ZSTD (SQL Server 2025+)'}.get(value, 'unassessed algorithm ' + str(value))


def predict(opts):
    rows = []
    valid = all(name in opts for name in NAMES)
    for name in NAMES:
        if name not in opts:
            continue
        iu, cfg, dyn, lo, hi = opts[name]
        if dyn not in (0, 1) or not (lo <= iu <= hi and lo <= cfg <= hi):
            valid = False
            continue
        if iu == 0 and cfg == 0:
            continue
        pending = PENDING_NONE if iu == cfg else PENDING_RECONFIGURE if dyn == 1 else PENDING_RESTART
        rows.append([name, str(iu), str(cfg), detail(name, iu), detail(name, cfg), pending,
                     TEMP_NOTE if name == TEMP else BACK_NOTE])
    if not valid:
        rows.append(list(UNKNOWN_ROW))
    return sorted(rows, key=lambda r: r[0].lower())


def seeded_ok(opts):
    if set(opts) != set(NAMES) or opts[TEMP][:3] != (0, 1, 0):
        return False
    iu, cfg, dyn, lo, hi = opts[BACK]
    return (iu == cfg and iu in (0, 1) and dyn in (0, 1) and lo <= iu <= hi
            and opts[TEMP][3] <= 0 <= 1 <= opts[TEMP][4])


def main(path, sa_text):
    opts = parse_sa(sa_text)
    if opts is None:
        print('FAIL: SA_READ is not canonical option items followed by E;')
        return 1
    if not seeded_ok(opts):
        print('FAIL: sa read does not show the seeded fixture (tempdb 1 configured, 0 in use, static; '
              'backup algorithm unchanged at baseline 0 or 1)')
        return 1
    try:
        with open(path, encoding='utf-8') as f:
            data = json.load(f, parse_constant=_reject_constant, parse_float=_finite_float,
                             object_pairs_hook=_no_duplicate_keys)
    except (OSError, ValueError, RecursionError):
        print('FAIL: cannot read results JSON')
        return 1
    if not isinstance(data, dict) or not isinstance(data.get('results'), dict):
        print('FAIL: expected results object')
        return 1
    server = data['results'].get('server')
    if not isinstance(server, dict) or not isinstance(server.get('S74'), dict):
        print('FAIL: expected results.server.S74 object')
        return 1
    check = server['S74']
    if 'error' in check:
        print('FAIL: S74 errored or was not judged as hc_reader')
        return 1
    rows = check.get('rows')
    if not isinstance(rows, list) or any(not isinstance(r, list) or len(r) != WIDTH
                                        or any(not isinstance(c, str) for c in r) for r in rows):
        print(f'FAIL: S74 expected rows of {WIDTH} strings')
        return 1
    want = predict(opts)
    got = sorted(rows, key=lambda r: r[0].lower())
    if [r[0] for r in want] != [r[0] for r in got]:
        print('FAIL: S74 listed options differ from sa prediction')
        return 1
    for g, w in zip(got, want):
        diff = [COLS[i] for i in range(WIDTH) if g[i] != w[i]]
        if diff:
            print(f"FAIL: S74 row {w[0]!r} differs from sa read in: {', '.join(diff)}")
            return 1
    print('proof: hc_reader ran S74 with every column matching sa; tempdb metadata 1 configured with 0 in use '
          f'(static, pending restart); backup compression algorithm {opts[BACK][1]} configured with '
          f'{opts[BACK][0]} in use, unchanged baseline. NOTE: {OFFLINE}')
    return 0


if __name__ == '__main__':
    if len(sys.argv) != 3:
        print('FAIL: expected results.json and SA_READ')
        sys.exit(1)
    sys.exit(main(sys.argv[1], sys.argv[2]))
