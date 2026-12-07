"""LAB ONLY: check that S68 ran as hc_reader and judged the lab server's own default language and
two digit year cutoff.

lab/seed-datelang.sql set 'default language' to 23 (British English) and 'two digit year cutoff' to
2030 (both dynamic: in use after RECONFIGURE). lab/run-lab.sh then reads, as sa and independent of
S68, both options in sys.configurations as 'O|<name>|<value_in_use>|<value>|<is_dynamic>;' and the
sys.syslanguages rows for the default language in use and configured as
'L|<langid>|<alias>|<dateformat>|<datefirst>;', and passes the string here.

The proof holds only if the reader's S68 rows are exactly the rows S68's rule predicts from sa's
read, every column compared (option, value_in_use, configured, default_value, language_in_use,
language_configured, pending, note), and sa's read shows the planted fixture. The pending, us_english
in use, language-not-visible and not-judged branches have offline tests only; the proof line says so.

Usage: python3 lab/assert-datelang.py OUT_DIR/results.json SA_READ
Exit 0 = proof holds; 1 = invalid input, S68 errored, or S68 did not match the prediction.
"""
import json
import math
import re
import sys

WIDTH = 8
COLS = ["option", "value_in_use", "configured", "default_value", "language_in_use",
        "language_configured", "pending", "note"]
LANG, YEAR = "default language", "two digit year cutoff"
NAMES = (LANG, YEAR)
PENDING_NONE = "none"
PENDING_RECONFIGURE = "configured value waits for RECONFIGURE"
PENDING_RESTART = "configured value waits for a service restart (static option)"
NOTE_LANG_DEFAULT = ("us_english (0) in use; the configured language is not in use yet; once applied, logins "
                     "created afterwards without DEFAULT_LANGUAGE get it")
NOTE_LANG_SET = ("logins created without DEFAULT_LANGUAGE get this language; it sets their date format and first "
                 "day of the week and the language of server messages, so a date string such as 01/02/2026 can "
                 "convert to another date than on a us_english server; existing logins keep their own language "
                 "and a client can set another per session; may be deliberate")
NOTE_YEAR_DEFAULT = "default 2049 in use; the configured value is not in use yet"
NOTE_YEAR_SET = ("two-digit years in date strings convert to years {lo} to {hi} (default 2049: 1950 to 2049), so "
                 "the same string can give another century than on a default server; Microsoft recommends "
                 "four-digit years; may be deliberate, for example to match OLE Automation clients, which use 2030")
NOTE_UNKNOWN = ("unknown: default language or two digit year cutoff has no single sys.configurations row, or a "
                "value outside its documented range")
UNKNOWN_ROW = ["(sys.configurations)", "unknown", "unknown", "unknown", "unknown", "unknown", "unknown",
               NOTE_UNKNOWN]
# (in use, configured, is_dynamic) per option, as seed-datelang.sql leaves them.
SEEDED = {LANG: (23, 23, 1), YEAR: (2030, 2030, 1)}
SEEDED_LANGS = {23: ("British English", "dmy", 1)}
OFFLINE = ("the pending, us_english in use, language-not-visible and not-judged branches are proven offline "
           "only in this run")
_INT = re.compile(r"-?[0-9]{1,10}\Z")
_ALIAS = re.compile(r"[A-Za-z][A-Za-z ]{0,63}\Z")
_DATEFORMAT = re.compile(r"(mdy|dmy|ymd|ydm|myd|dym)\Z")


def _reject_constant(name):
    raise ValueError(name)


def _finite_float(s):
    # parse_constant sees only NaN/Infinity literals; 1e999 overflows to inf via parse_float.
    v = float(s)
    if not math.isfinite(v):
        raise ValueError(s)
    return v


def _no_duplicate_keys(pairs):
    # json.load keeps the last of repeated keys, so a duplicate "S68" or "rows" could hide an error
    # or an unexpected row behind a later valid one. Refuse any repeated key.
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError("duplicate key")
        out[key] = value
    return out


def _int(s):
    """Only ASCII digits with an optional '-', 1-10 digits, in the int range."""
    if not _INT.match(s):
        return None
    v = int(s)
    return v if -2**31 <= v < 2**31 else None


def parse_sa(text):
    """Return ({name: (in_use, cfg, dyn)}, {langid: (alias, dateformat, datefirst)}) or None if
    malformed or a name/langid repeats or is unknown."""
    if not isinstance(text, str) or not text.endswith(";"):
        return None
    opts, langs = {}, {}
    for item in text[:-1].split(";"):
        parts = item.split("|")
        if len(parts) != 5:
            return None
        if parts[0] == "O":
            if parts[1] not in NAMES or parts[1] in opts:
                return None
            in_use, cfg = _int(parts[2]), _int(parts[3])
            if in_use is None or cfg is None or parts[4] not in ("0", "1"):
                return None
            opts[parts[1]] = (in_use, cfg, int(parts[4]))
        elif parts[0] == "L":
            langid, first = _int(parts[1]), _int(parts[4])
            if (langid is None or langid in langs or first is None or not 1 <= first <= 7
                    or not _ALIAS.match(parts[2]) or not _DATEFORMAT.match(parts[3])):
                return None
            langs[langid] = (parts[2], parts[3], first)
        else:
            return None
    return opts, langs


def _pending(in_use, cfg, dyn):
    return PENDING_NONE if cfg == in_use else (PENDING_RECONFIGURE if dyn == 1 else PENDING_RESTART)


def _label(langid, langs):
    if langid in langs:
        alias, fmt, first = langs[langid]
        return f"{alias} (langid {langid}, dateformat {fmt}, datefirst {first})"
    return f"langid {langid} (no sys.syslanguages row visible)"


def predict(opts, langs):
    """S68's rule applied to sa's read: the expected rows, ordered by option name (ORDER BY 1)."""
    rows = []
    lg, yr = opts.get(LANG), opts.get(YEAR)
    lg_ok = lg is not None and 0 <= lg[0] <= 9999 and 0 <= lg[1] <= 9999
    yr_ok = yr is not None and 1753 <= yr[0] <= 9999 and 1753 <= yr[1] <= 9999
    if lg_ok:
        iu, cfg, dyn = lg
        if iu != 0 or cfg != 0:
            rows.append([LANG, str(iu), str(cfg), "0", _label(iu, langs), _label(cfg, langs),
                         _pending(iu, cfg, dyn), NOTE_LANG_DEFAULT if iu == 0 else NOTE_LANG_SET])
    if yr_ok:
        iu, cfg, dyn = yr
        if iu != 2049 or cfg != 2049:
            note = NOTE_YEAR_DEFAULT if iu == 2049 else NOTE_YEAR_SET.format(lo=iu - 99, hi=iu)
            rows.append([YEAR, str(iu), str(cfg), "2049", "n/a", "n/a", _pending(iu, cfg, dyn), note])
    if not (lg_ok and yr_ok):
        rows.append(list(UNKNOWN_ROW))
    return sorted(rows, key=lambda r: r[0].lower())


def main(path, sa_text):
    parsed = parse_sa(sa_text)
    if parsed is None:
        print("FAIL: SA_READ is not 'O|<option>|<in use>|<configured>|<is_dynamic>;' and "
              "'L|<langid>|<alias>|<dateformat>|<datefirst>;' items for S68")
        return 1
    opts, langs = parsed
    if opts != SEEDED or langs != SEEDED_LANGS:
        print("FAIL: sa's read does not show the seeded fixture (default language 23, British English dmy "
              "datefirst 1, and two digit year cutoff 2030 in use and configured; seed-datelang.sql)")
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
    check = server.get("S68")
    if not isinstance(check, dict):
        print("FAIL: S68 missing or invalid check object")
        return 1
    if "error" in check:
        print("FAIL: S68 errored (or was not judged) as hc_reader")
        return 1
    rows = check.get("rows")
    if not isinstance(rows, list) or any(
        not isinstance(row, list) or len(row) != WIDTH
        or any(not isinstance(cell, str) for cell in row) for row in rows
    ):
        print(f"FAIL: S68 expected rows of {WIDTH} strings")
        return 1
    want = predict(opts, langs)
    got = sorted(rows, key=lambda r: r[0].lower())
    if [r[0] for r in got] != [r[0] for r in want]:
        print(f"FAIL: S68 listed options {[r[0] for r in got]}; sa's read predicts {[r[0] for r in want]}")
        return 1
    for g, w in zip(got, want):
        diff = [COLS[i] for i in range(WIDTH) if g[i] != w[i]]
        if diff:
            print(f"FAIL: S68 row {w[0]!r} differs from sa's read in: {', '.join(diff)}")
            return 1
    if sorted(r[0] for r in want) != sorted([LANG, YEAR]):
        print("FAIL: the planted default language and two digit year cutoff rows are not exactly predicted")
        return 1
    print(f"proof: hc_reader ran S68 and listed exactly the {len(want)} row(s) sa's read predicts "
          f"(default language {opts[LANG][0]} = {langs[opts[LANG][0]][0]} in use and configured; two digit "
          f"year cutoff {opts[YEAR][0]} in use and configured). NOTE: {OFFLINE}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("FAIL: expected a results.json path and SA_READ ('O|...;' option and 'L|...;' language items)")
        sys.exit(1)
    sys.exit(main(sys.argv[1], sys.argv[2]))
