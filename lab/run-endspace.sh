#!/usr/bin/env bash
# LAB ONLY: a database name that ends with a space, read through a real sqlcmd.
# lab/run-lab.sh calls this after every assertion has passed, so this database changes no proof.
#
# Usage: DOCKER="docker" bash lab/run-endspace.sh CONTAINER_NAME OUT_DIR
# Needs MSSQL_SA_PASSWORD and HC_PW of that lab container in the environment.
set -euo pipefail
NAME="$1"
OUT="$2"
DOCKER="${DOCKER:-docker}"
SQLCMD=/opt/mssql-tools18/bin/sqlcmd
HERE="$(cd "$(dirname "$0")" && pwd)"
cd "$(dirname "$HERE")"
[[ ! -e "$OUT" ]] || { echo "FAIL: output already exists"; exit 1; }

# '=' ignores a space at the end and DATALENGTH does not: the stored name must have 12 characters.
if ! SQLCMDPASSWORD="$MSSQL_SA_PASSWORD" $DOCKER exec -i -e SQLCMDPASSWORD "$NAME" \
     $SQLCMD -S localhost -U sa -C -b -i /dev/stdin >/dev/null 2>&1 <<'SQL'
SET NOCOUNT ON;
CREATE DATABASE [LabEndSpace ]
  ON (NAME = LabEndSpace_data, FILENAME = '/var/opt/mssql/data/LabEndSpace.mdf')
  LOG ON (NAME = LabEndSpace_log, FILENAME = '/var/opt/mssql/data/LabEndSpace.ldf');
GO
IF NOT EXISTS (SELECT 1 FROM sys.databases WHERE name = N'LabEndSpace' AND DATALENGTH(name) = 24)
  THROW 50900, 'the database name did not keep its space at the end', 1;
GO
SQL
then
  echo "FAILED: could not plant the database whose name ends with a space (output withheld)"; exit 1
fi

SQLCMDPASSWORD="$HC_PW" python3 -m sqlhc --server localhost --user hc_reader --trust-cert \
  --sqlcmd "$SQLCMD" --docker "$NAME" --docker-cmd "$DOCKER" --out "$OUT"
python3 "$HERE/verify-endspace.py" "$OUT"
