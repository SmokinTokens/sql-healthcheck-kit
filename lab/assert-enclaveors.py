"""LAB ONLY: check that S75 ran as hc_reader and judged the lab server's own column encryption enclave
type and openrowset auto_create_statistics options.

lab/seed-enclaveors.sql configured 'openrowset auto_create_statistics' 0 and ran RECONFIGURE (a dynamic
option then shows 0 in use; a static one keeps 1 in use, pending a restart). 'column encryption enclave
type' is a control: absent on this build (Learn says it is Windows only), or 0 in use and configured.
lab/run-lab.sh then reads, as sa and independent of S75, the two options in sys.configurations as
'O|<name>|<value_in_use>|<value>|<is_dynamic>|<minimum>|<maximum>;' items (ordered by name) followed by
one 'E;' end marker, and passes the string here. The valid range of each option is that row's own
minimum and maximum, never a hard-coded number.

The proof holds only if the reader's S75 rows are exactly the rows S75's rule predicts from sa's read,
every column compared (option, value_in_use, configured, default_value, in_use_detail,
configured_detail, pending, note), and sa's read shows the planted fixture. The not-judged branch, a
listed column encryption enclave type row and the static/pending shape that this build does not show
have offline tests only; the proof line says so.

Usage: python3 lab/assert-enclaveors.py OUT_DIR/results.json SA_READ
Exit 0 = proof holds; 1 = invalid input, S75 errored, or S75 did not match the prediction.
"""
import json
import math
import re
import sys

COLS = ["option", "value_in_use", "configured", "default_value", "in_use_detail", "configured_detail",
        "pending", "note"]
WIDTH = len(COLS)
ENCLAVE = "column encryption enclave type"
ORS = "openrowset auto_create_statistics"
NAMES = (ENCLAVE, ORS)
DEFAULT = {ENCLAVE: 0, ORS: 1}
PENDING_NONE = "none"
PENDING_RECONFIGURE = "configured value waits for RECONFIGURE"
PENDING_RESTART = "configured value waits for a service restart (static option)"
NOTE_ENCLAVE_OFF = "no secure enclave in use; a configured enclave type is not in use yet"
NOTE_ENCLAVE_ON = ("informational: an enclave type for Always Encrypted with secure enclaves is in use; this does "
                   "not prove the enclave started (Microsoft says sys.dm_column_encryption_enclave then has "
                   "exactly one row) or that any column uses it; client drivers must also turn on enclave "
                   "computations, and Microsoft lists HGS attestation or no attestation for SQL Server VBS "
                   "enclaves; may be deliberate")
NOTE_ORS_OFF = ("off in use: OPENROWSET queries over external files may then run without automatically created "
                "column statistics, which can give the optimizer poorer estimates; Microsoft Learn has no page "
                "for this option, so its exact scope is not documented; automatic creation is synchronous, so "
                "it may be off on purpose; may be deliberate")
NOTE_ORS_ON = "on (1) in use; a configured value is not in use yet"
NOTE_ORS_OTHER = "unassessed value in use; Microsoft Learn has no page for this option; may be deliberate"
NOTE_UNKNOWN = ("unknown: openrowset auto_create_statistics has no single sys.configurations row, or column "
                "encryption enclave type has more than one, or a value is outside the minimum and maximum on "
                "its own row, or no is_dynamic 0 or 1")
UNKNOWN_ROW = ["(sys.configurations)"] + ["unknown"] * 6 + [NOTE_UNKNOWN]
OFFLINE = ("the not-judged branch, a listed column encryption enclave type row and the other pending shape are "
           "proven offline only in this run")
# Both options, their minimum and maximum are nonnegative, and sqlcmd prints a canonical integer: no sign,
# no leading zero.
_INT = re.compile(r"(0|[1-9][0-9]{0,9})\Z")


def _reject_constant(name):
    raise ValueError(name)


def _finite_float(s):
    # parse_constant sees only NaN/Infinity literals; 1e999 overflows to inf via parse_float.
    v = float(s)
    if not math.isfinite(v):
        raise ValueError(s)
    return v


def _no_duplicate_keys(pairs):
    # json.load keeps the last of repeated keys, so a duplicate "S75" or "rows" could hide an error
    # or an unexpected row behind a later valid one. Refuse any repeated key.
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError("duplicate key")
        out[key] = value
    return out


def _int(s):
    """Only 1-10 ASCII digits, no sign and no leading zero, in 0..2,147,483,647."""
    if not _INT.match(s):
        return None
    v = int(s)
    return v if 0 <= v < 2**31 else None


def parse_sa(text):
    """Return {name: (in_use, cfg, dyn, minimum, maximum)} or None if malformed, a name repeats or is
    unknown, or the single trailing 'E' end marker is missing."""
    if not isinstance(text, str) or not text.endswith("E;"):
        return None
    body = text[:-2]
    if body and not body.endswith(";"):
        return None
    opts = {}
    for item in (body[:-1].split(";") if body else []):
        parts = item.split("|")
        if len(parts) != 7 or parts[0] != "O" or parts[1] not in NAMES or parts[1] in opts:
            return None
        in_use, cfg, lo, hi = _int(parts[2]), _int(parts[3]), _int(parts[5]), _int(parts[6])
        if in_use is None or cfg is None or lo is None or hi is None or parts[4] not in ("0", "1"):
            return None
        opts[parts[1]] = (in_use, cfg, int(parts[4]), lo, hi)
    return opts


def _pending(in_use, cfg, dyn):
    return PENDING_NONE if cfg == in_use else (PENDING_RECONFIGURE if dyn == 1 else PENDING_RESTART)


def detail(name, v):
    if name == ENCLAVE:
        return {0: "no secure enclave", 1: "VBS (virtualization-based security)"}.get(
            v, "unassessed enclave type " + str(v))
    return {0: "off", 1: "on"}.get(v, "unassessed value " + str(v))


def _note(name, iu):
    if name == ENCLAVE:
        return NOTE_ENCLAVE_OFF if iu == 0 else NOTE_ENCLAVE_ON
    return NOTE_ORS_OFF if iu == 0 else NOTE_ORS_ON if iu == 1 else NOTE_ORS_OTHER


def predict(opts):
    """S75's rule applied to sa's read: the expected rows, ordered by option name (ORDER BY 1).
    openrowset auto_create_statistics is required; column encryption enclave type is optional."""
    rows = []
    ok = ORS in opts
    for name in NAMES:
        got = opts.get(name)
        if got is None:
            continue
        if got[2] not in (0, 1) or not (got[3] <= got[0] <= got[4] and got[3] <= got[1] <= got[4]):
            ok = False
            continue
        iu, cfg, dyn = got[:3]
        if iu == DEFAULT[name] and cfg == DEFAULT[name]:
            continue
        rows.append([name, str(iu), str(cfg), str(DEFAULT[name]), detail(name, iu), detail(name, cfg),
                     _pending(iu, cfg, dyn), _note(name, iu)])
    if not ok:
        rows.append(list(UNKNOWN_ROW))
    return sorted(rows, key=lambda r: r[0].lower())


def seeded_ok(opts):
    """sa's read shows the planted fixture: openrowset auto_create_statistics configured 0, 0 in use when
    dynamic, 1 still in use when static; column encryption enclave type absent or 0 in use and configured."""
    if ORS not in opts:
        return False
    iu, cfg, dyn = opts[ORS][:3]
    if cfg != 0 or iu != (0 if dyn == 1 else 1):
        return False
    if ENCLAVE in opts and opts[ENCLAVE][:2] != (0, 0):
        return False
    return True


def main(path, sa_text):
    opts = parse_sa(sa_text)
    if opts is None:
        print("FAIL: SA_READ is not 'O|<option>|<in use>|<configured>|<is_dynamic>|<minimum>|<maximum>;' "
              "items for S75 followed by 'E;'")
        return 1
    if not seeded_ok(opts):
        print("FAIL: sa's read does not show the seeded fixture (openrowset auto_create_statistics 0 configured, "
              "0 in use when dynamic; column encryption enclave type absent or 0; seed-enclaveors.sql)")
        return 1
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f, parse_constant=_reject_constant, parse_float=_finite_float,
                             object_pairs_hook=_no_duplicate_keys)
    except (OSError, ValueError, RecursionError):
        print("FAIL: cannot read results JSON")
        return 1
    if not isinstance(data, dict) or not isinstance(data.get("results"), dict):
        print("FAIL: expected results object")
        return 1
    server = data["results"].get("server")
    if not isinstance(server, dict):
        print("FAIL: expected results.server object")
        return 1
    check = server.get("S75")
    if not isinstance(check, dict):
        print("FAIL: S75 missing or invalid check object")
        return 1
    if "error" in check:
        print("FAIL: S75 errored (or was not judged) as hc_reader")
        return 1
    rows = check.get("rows")
    if not isinstance(rows, list) or any(
        not isinstance(row, list) or len(row) != WIDTH
        or any(not isinstance(cell, str) for cell in row) for row in rows
    ):
        print(f"FAIL: S75 expected rows of {WIDTH} strings")
        return 1
    want = predict(opts)
    got = sorted(rows, key=lambda r: r[0].lower())
    if [r[0] for r in got] != [r[0] for r in want]:
        print(f"FAIL: S75 listed options {[r[0] for r in got]}; sa's read predicts {[r[0] for r in want]}")
        return 1
    for g, w in zip(got, want):
        diff = [COLS[i] for i in range(WIDTH) if g[i] != w[i]]
        if diff:
            print(f"FAIL: S75 row {w[0]!r} differs from sa's read in: {', '.join(diff)}")
            return 1
    if [r[0] for r in want] != [ORS]:
        print("FAIL: the planted openrowset auto_create_statistics row is not exactly predicted")
        return 1
    enclave = ("absent" if ENCLAVE not in opts
               else f"{opts[ENCLAVE][1]} configured with {opts[ENCLAVE][0]} in use, not listed")
    print(f"proof: hc_reader ran S75 and listed exactly the {len(want)} row(s) sa's read predicts "
          f"(openrowset auto_create_statistics {opts[ORS][1]} configured with {opts[ORS][0]} in use; column "
          f"encryption enclave type {enclave}). NOTE: {OFFLINE}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("FAIL: expected a results.json path and SA_READ ('O|...;' option items then 'E;')")
        sys.exit(1)
    sys.exit(main(sys.argv[1], sys.argv[2]))
