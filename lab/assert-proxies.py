"""LAB ONLY: check that S49 ran as hc_reader and listed only the planted proxy grants.

lab/seed-proxies.sql plants four SQL Agent proxies on one credential (lab_s49_cred, identity
lab_s49_identity) and fails unless the (proxy, flags, sid) grantee rows are exactly:
  LabProxyCmd      enabled, CmdExec + PowerShell, granted to lab_s49_user (login),
                   lab_s49_role (msdb role) and sysadmin (fixed server role); no sa grant, because
                   SQL Server refuses to grant a proxy to a sysadmin member (they can use any proxy)
  LabProxyNoGrant  enabled, CmdExec, no grantee                                (not listed)
  LabProxyOff      disabled, CmdExec, granted to lab_s49_user                  (not listed)
  LabProxySnap     enabled, Snapshot only, granted to lab_s49_user             (not listed)
SA_READ is 'proxy_id|user_sid|role_sid' as sa read it (lab/run-lab.sh): LabProxyCmd's
msdb.dbo.sysproxies proxy_id, SUSER_SID('lab_s49_user') and lab_s49_role's msdb sid, the sids
in CONVERT(varchar, sid, 1) form. The lab container is SQL Server on Linux, so every row carries
the Linux note. The reader's S49 result must then be exactly two rows, in this order
(ORDER BY proxy, proxy_id, grantee, grantee_sid):
  ["LabProxyCmd", ID, "CmdExec, PowerShell", "lab_s49_role", "msdb role", ROLE_SID, CRED, IDENT, LINUX]
  ["LabProxyCmd", ID, "CmdExec, PowerShell", "lab_s49_user", "login", USER_SID, CRED, IDENT, LINUX]
and no check error (a reader that cannot read the proxy tables or lacks VIEW ANY DEFINITION).

Usage: python3 lab/assert-proxies.py OUT_DIR/results.json SA_READ
Exit 0 = proof holds; 1 = invalid input, S49 errored, or S49 did not list exactly the planted rows.
"""
import json
import re
import sys

COLS = ["proxy", "proxy_id", "subsystems", "grantee", "grantee_type", "grantee_sid", "credential",
        "credential_identity", "note"]
LINUX = ("Linux: these Agent subsystems are not supported here, so no job step can use this proxy "
         "on this server")
OFFLINE = ("the Windows note, ActiveScripting, fixed-server-role, direct-sysadmin-member, "
           "unresolved-principal and not-judged branches are proven offline only")
ID_RE = re.compile(r"[1-9][0-9]{0,8}", re.ASCII)
SID_RE = re.compile(r"0x[0-9A-F]{2,170}", re.ASCII)


def _reject_constant(name):
    raise ValueError(name)


def parse_sa(sa_read):
    """'proxy_id|user_sid|role_sid' -> tuple, or None if any part is malformed."""
    if not isinstance(sa_read, str) or len(sa_read) > 400:
        return None
    parts = sa_read.split("|")
    if len(parts) != 3 or not ID_RE.fullmatch(parts[0]):
        return None
    if not all(SID_RE.fullmatch(s) and len(s) % 2 == 0 for s in parts[1:]) or parts[1] == parts[2]:
        return None
    return tuple(parts)


def planted(proxy_id, user_sid, role_sid):
    base = ["LabProxyCmd", proxy_id, "CmdExec, PowerShell"]
    tail = ["lab_s49_cred", "lab_s49_identity", LINUX]
    return [base + ["lab_s49_role", "msdb role", role_sid] + tail,
            base + ["lab_s49_user", "login", user_sid] + tail]


def main(path, sa_read):
    sa = parse_sa(sa_read)
    if sa is None:
        print("FAIL: SA_READ must be 'proxy_id|user_sid|role_sid' (1-9 ASCII digits, two distinct 0x sids)")
        return 1
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f, parse_constant=_reject_constant)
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
    check = server.get("S49")
    if not isinstance(check, dict):
        print("FAIL: S49 missing or invalid check object")
        return 1
    if "error" in check:
        print("FAIL: S49 errored as hc_reader")
        return 1
    rows = check.get("rows")
    if not isinstance(rows, list) or any(
        not isinstance(row, list) or len(row) != len(COLS)
        or any(not isinstance(cell, str) for cell in row) for row in rows
    ):
        print(f"FAIL: S49 expected rows of {len(COLS)} strings")
        return 1
    want = planted(*sa)
    if len(rows) != len(want):
        print(f"FAIL: S49 expected exactly the {len(want)} planted rows, got {len(rows)}")
        return 1
    for n, (got, exp) in enumerate(zip(rows, want), 1):
        diff = [c for c, g, e in zip(COLS, got, exp) if g != e]
        if diff:
            print(f"FAIL: S49 row {n} differs from the planted LabProxyCmd grant in: {', '.join(diff)}")
            return 1
    print("proof: hc_reader ran S49: listed exactly LabProxyCmd's grants to lab_s49_role (msdb role) "
          "and lab_s49_user (login), with the sids sa read, and credential lab_s49_cred "
          "(lab_s49_identity); the sysadmin role grant, LabProxyNoGrant (no grantee), "
          f"LabProxyOff (disabled) and LabProxySnap (Snapshot only) were not listed. NOTE: {OFFLINE}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("FAIL: expected results.json path and SA_READ")
        sys.exit(1)
    sys.exit(main(sys.argv[1], sys.argv[2]))
