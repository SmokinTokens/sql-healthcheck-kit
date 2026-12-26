# AGENTS.md: sql-healthcheck-kit. Routing + hard rules for coding agents.
Read this first, then open only the folder your task names. `README.md` owns user-facing behaviour; `toolkit/README.md` owns the installer. They win over this map.

## Hard rules
- Public repo. No secrets, server names, client data or private paths in any file, test or commit message. Changes land by pull request; required check `ci-ok`.
- Checks are read-only. Every query in `sqlhc/checks.py` must pass the guard in `sqlhc/runner.py` (no writes, `INTO`, `EXEC`, `OPENROWSET`, `WAITFOR`, stacked statements, `GO`). Never weaken the guard to make a check fit.
- Never run `lab/seed-*.sql` on a real server: they plant defects on purpose. Lab = throwaway container only.
- Passwords come from the environment (`HC_PW`, `SQLCMDPASSWORD`), never the command line.
- Never hand-edit `docs/sample.*`: rebuild with `python3 docs/make-samples.py`. Never create or refresh a lab proof by hand (`docs/lab.md`, "Lab proofs").
- `TrustServerCertificate` / `--trust-cert` only in an isolated lab, never as advice for real servers.

## Where things live
| Path | Holds |
|---|---|
| `sqlhc/` | The tool. Entry `python3 -m sqlhc` (`__main__.py`); `checks.py` (SQL per check), `runner.py` (guard + sqlcmd), `redact.py`, `summary.py`, `html_report.py`, `compare.py` (re-check diff), `lab_proofs.py` |
| `sql/` | `grant-reader.sql` / `remove-reader.sql` (least-privilege login) |
| `tests/` | Offline tests `test_*.py` + `fixtures/` (no SQL Server needed) |
| `lab/` | Lab driver `run-lab.sh`, `seed-*.sql` (planted defects), `assert-*.py` (one per check), `workload.sql` |
| `docs/` | `checks.md` (one entry per check), `safety.md`, `lab.md`, `compare.md`; `sample-results.json` (source) and generated `sample.md` / `sample.html`; `make-samples.py` |
| `toolkit/` | PowerShell DBA toolkit installer (`Install-DbaToolkit.ps1`, `Uninstall-DbaToolkit.ps1`, `lab/`) |
| `third_party_licenses/` | Licenses of tools the toolkit installs |
| `.github/workflows/ci.yml` | CI (`ci-ok`): `python -m pytest -q tests` on Python 3.14 |

## Route by what just happened
All paths are from the repo root.
| When | Read (max 2) | Stop at |
|---|---|---|
| New or changed check | `sqlhc/checks.py` + its `tests/test_*.py` | Offline tests green; add `lab/seed-<x>.sql` + `lab/assert-<x>.py` if it needs lab proof |
| Report or summary change | `sqlhc/summary.py` or `sqlhc/html_report.py` + `tests/test_html_report.py` | Tests green + `python3 docs/make-samples.py` rebuilt |
| Redaction change | `sqlhc/redact.py` + its test | Tests green; no real names in fixtures |
| Lab proof stale | `docs/lab.md` "Lab proofs" + `lab/run-lab.sh` | New lab run into a new out dir; proofs copied per `docs/lab.md` |
| Toolkit installer change | `toolkit/README.md` + the `.ps1` file | Toolkit lab (`toolkit/lab/`) run named in the PR |

## Run the tests
- Offline (what CI runs): `python3 -m pytest -q tests` (or `python3 -m unittest discover -s tests`)
- Rebuild samples: `python3 docs/make-samples.py`
- Lab (Docker, throwaway): `bash lab/run-lab.sh sqlhc-lab <new-out-dir>`; remove the container after.

## Done
- Offline tests green, samples rebuilt if output changed, no private data in the diff, change on a branch for a PR. Name the commands you ran.
