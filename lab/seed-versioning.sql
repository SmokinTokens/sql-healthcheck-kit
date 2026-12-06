-- LAB ONLY. Never run this on a real server.
-- Plants the S60 (forced parameterization and row versioning) fixture on a throwaway container:
--   ParamForced  PARAMETERIZATION FORCED                              -> S60 lists it (parameterization FORCED)
--   SnapAllow    ALLOW_SNAPSHOT_ISOLATION ON                          -> S60 lists it (allow snapshot isolation ON)
--   RcsiOn       READ_COMMITTED_SNAPSHOT ON WITH ROLLBACK IMMEDIATE   -> S60 lists it (read committed snapshot ON)
--   VerControl   defaults (SIMPLE, OFF, OFF) (control)                -> not listed
-- No server option is changed. No table or transaction is created:
-- S60 reads settings only. The new databases are idle, so ALLOW_SNAPSHOT_ISOLATION goes straight
-- to ON (no PENDING_ON) and ROLLBACK IMMEDIATE only guards against a stray connection.
-- lab/run-lab.sh then reads every database's settings as sa, and lab/assert-versioning.py
-- predicts every column of the reader's S60 rows from that read.
-- Run it as sa on a disposable container (lab/run-lab.sh does this).
SET NOCOUNT ON;
USE master;
GO
IF DB_ID('ParamForced') IS NOT NULL OR DB_ID('SnapAllow') IS NOT NULL OR DB_ID('RcsiOn') IS NOT NULL
   OR DB_ID('VerControl') IS NOT NULL
  THROW 50170, 'seed-versioning: already seeded; run it once on a fresh lab container.', 1;
GO
CREATE DATABASE ParamForced;
GO
CREATE DATABASE SnapAllow;
GO
CREATE DATABASE RcsiOn;
GO
CREATE DATABASE VerControl;
GO
ALTER DATABASE ParamForced SET PARAMETERIZATION FORCED;
GO
ALTER DATABASE SnapAllow SET ALLOW_SNAPSHOT_ISOLATION ON;
GO
ALTER DATABASE RcsiOn SET READ_COMMITTED_SNAPSHOT ON WITH ROLLBACK IMMEDIATE;
GO
-- Fail loudly if the fixture is not what lab/assert-versioning.py expects.
IF NOT EXISTS (SELECT 1 FROM sys.databases WHERE name = N'ParamForced' AND is_parameterization_forced = 1
               AND snapshot_isolation_state = 0 AND is_read_committed_snapshot_on = 0)
  THROW 50171, 'seed-versioning: ParamForced is not FORCED with both row versioning options off.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.databases WHERE name = N'SnapAllow' AND is_parameterization_forced = 0
               AND snapshot_isolation_state = 1 AND is_read_committed_snapshot_on = 0)
  THROW 50172, 'seed-versioning: SnapAllow is not ALLOW_SNAPSHOT_ISOLATION ON (only).', 1;
IF NOT EXISTS (SELECT 1 FROM sys.databases WHERE name = N'RcsiOn' AND is_parameterization_forced = 0
               AND snapshot_isolation_state = 0 AND is_read_committed_snapshot_on = 1)
  THROW 50173, 'seed-versioning: RcsiOn is not READ_COMMITTED_SNAPSHOT ON (only).', 1;
IF NOT EXISTS (SELECT 1 FROM sys.databases WHERE name = N'VerControl' AND is_parameterization_forced = 0
               AND snapshot_isolation_state = 0 AND is_read_committed_snapshot_on = 0)
  THROW 50174, 'seed-versioning: VerControl is not at the defaults (SIMPLE, OFF, OFF).', 1;
PRINT 'seed-versioning: ParamForced FORCED, SnapAllow snapshot ON, RcsiOn RCSI ON, VerControl defaults (control)';
GO
