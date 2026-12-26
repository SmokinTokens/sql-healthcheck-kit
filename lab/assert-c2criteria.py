"""LAB ONLY: S76 baseline equality with sa; never enable either option for this proof.

SA_READ is an independent sys.configurations read encoded as
O|name|value_in_use|value|is_dynamic|minimum|maximum; items followed by E;.
Every output column is compared with an independent prediction. Only two unchanged
0/0 static controls qualify for this live baseline proof. Enabled, pending and
not-judged branches are exercised offline only, not live permission evidence.
Usage: python3 lab/assert-c2criteria.py OUT_DIR/results.json SA_READ
Exit 0 = baseline matched; 1 = malformed input, error, mismatch or unsafe baseline.
"""
import json
import math
import re
import sys

COLS = ['option', 'value_in_use', 'configured', 'default_value', 'concern', 'pending', 'note']
WIDTH = len(COLS)
C2 = 'c2 audit mode'
CC = 'common criteria compliance enabled'
NAMES = (C2, CC)
CONCERN = {C2: 'medium', CC: 'low'}
PENDING_RESTART = 'configured value waits for a service restart (static option)'
NOTE_OFF = 'off (0) in use; configured on, not in use yet'
NOTE_C2 = ('on: deprecated C2 auditing writes audit records to trace files in the default data directory; '
           'if SQL Server cannot write the audit records it can shut down; review performance, storage and '
           'retention with the owner')
NOTE_CC = ('on: Common Criteria changes residual information protection, login statistics and permission '
           'precedence (table-level DENY overrides column-level GRANT); may be required by policy; this '
           'setting alone does not prove compliance or security')
NOTE_UNKNOWN = ('unknown: no single valid row for each C2 and Common Criteria option, values outside their '
                'own minimum and maximum, or invalid static metadata')
UNKNOWN_ROW = ['(sys.configurations)', 'unknown', 'unknown', 'unknown', 'unknown', 'unknown', NOTE_UNKNOWN]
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
    if not isinstance(text, str) or not _INT.fullmatch(text):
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
        values = tuple(_int(p) for p in parts[2:])
        if any(v is None for v in values) or parts[4] != '0':
            return None
        opts[parts[1]] = values
    return opts


def predict(opts):
    """Independent rule for relational offline controls and the sa baseline read."""
    rows = []
    ok = True
    for name in NAMES:
        got = opts.get(name)
        if (got is None or any(v is None for v in got) or got[2] != 0
                or not (got[3] <= got[0] <= got[4] and got[3] <= got[1] <= got[4])):
            ok = False
            continue
        iu, cfg = got[:2]
        if iu == 0 and cfg == 0:
            continue
        note = NOTE_OFF if iu == 0 else (NOTE_C2 if name == C2 else NOTE_CC)
        rows.append([name, str(iu), str(cfg), '0', CONCERN[name],
                     'none' if iu == cfg else PENDING_RESTART, note])
    if not ok:
        rows.append(list(UNKNOWN_ROW))
    return sorted(rows, key=lambda row: row[0])


def main(path, sa_text):
    opts = parse_sa(sa_text)
    if opts is None:
        print('FAIL: SA_READ is malformed or has duplicate options or invalid static metadata')
        return 1
    want = predict(opts)
    if UNKNOWN_ROW in want:
        print('FAIL: sa baseline is missing a valid in-range static option')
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
    if not isinstance(server, dict):
        print('FAIL: expected results.server object')
        return 1
    check = server.get('S76')
    if not isinstance(check, dict) or 'error' in check:
        print('FAIL: S76 missing, invalid or errored as hc_reader')
        return 1
    rows = check.get('rows')
    if not isinstance(rows, list) or any(
        not isinstance(row, list) or len(row) != WIDTH
        or any(not isinstance(cell, str) for cell in row) for row in rows
    ):
        print(f'FAIL: S76 expected rows of {WIDTH} strings')
        return 1
    got = sorted(rows, key=lambda row: row[0])
    if [row[0] for row in got] != [row[0] for row in want]:
        print('FAIL: S76 listed options differ from sa prediction')
        return 1
    for actual, expected in zip(got, want):
        diff = [COLS[i] for i in range(WIDTH) if actual[i] != expected[i]]
        if diff:
            print(f"FAIL: S76 row {expected[0]!r} differs from sa's read in: {', '.join(diff)}")
            return 1
    if any(opts[name][:2] != (0, 0) for name in NAMES):
        print('FAIL: sa baseline is not both unchanged off controls; enabled/pending branches are offline only')
        return 1
    print('proof: hc_reader ran S76 and matched sa on both unchanged off controls; '
          'enabled and pending branches are proven offline only')
    return 0


if __name__ == '__main__':
    if len(sys.argv) != 3:
        print('FAIL: expected a results.json path and SA_READ')
        sys.exit(1)
    sys.exit(main(sys.argv[1], sys.argv[2]))
