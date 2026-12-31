"""LAB ONLY: check the collector run that lab/run-endspace.sh makes with a real sqlcmd.

v0.3.0 dropped the space and opened the database under the shorter name. The database list and
the check rows must give the true name, and the database must be skipped and reported, not opened.

Usage: python3 lab/verify-endspace.py OUT_DIR
Exit 0 = all of this holds; 1 = it does not, or the files cannot be read.
"""
import json
import os
import sys

NAME = "LabEndSpace "
SHORT = NAME.rstrip(" ")


def problems(data, report):
    out = []
    if data["skipped_dbs"] != [NAME]:
        out.append("skipped_dbs is not exactly the planted name with its space")
    opened = data["dbs"] + data["restricted_dbs"] + list(data["results"]["db"])
    if any(n.rstrip(" ") == SHORT for n in opened):
        out.append("the database is in the list of opened databases")
    s02 = data["results"]["server"]["S02"]
    if "error" in s02 or [r[0] for r in s02["rows"] if r[0].rstrip(" ") == SHORT] != [NAME]:
        out.append("S02 does not list the database once, with its space")
    if "Skipped 1 database(s) with unusual names." not in report:
        out.append("the report does not say that one database was skipped")
    return out


def main(argv):
    try:
        with open(os.path.join(argv[0], "results.json"), encoding="utf-8") as f:
            data = json.load(f)
        with open(os.path.join(argv[0], "report.md"), encoding="utf-8") as f:
            bad = problems(data, f.read())
    except (IndexError, KeyError, TypeError, OSError, ValueError) as e:
        print(f"FAIL: the end-space run cannot be read ({type(e).__name__})")
        return 1
    for line in bad:
        print("FAIL: " + line)
    if not bad:
        print("ok: a database name that ends with a space is skipped with its true name; "
              "S02 shows it with the space")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
