-- LAB ONLY. Never run this on a real server.
-- Plants database states for S41 (databases not ONLINE or not MULTI_USER):
--   StateOffline  taken OFFLINE            -> S41 lists it (or, if this login cannot see the
--                                             OFFLINE row in sys.databases, the single
--                                             '(not visible to this login)' row counts it)
--   StateSingle   ONLINE but SINGLE_USER   -> S41 lists it
--   StateOnline   ONLINE and MULTI_USER    -> not listed (control)
-- RESTRICTED_USER, RESTORING, SUSPECT, RECOVERY_PENDING and EMERGENCY are proven offline only:
-- the reader login cannot open a RESTRICTED_USER database, which the tool's own privilege
-- probe treats as a failed probe, and the damage states cannot be planted safely here.
-- WITH NO_WAIT: fail at once instead of waiting if any connection is open (none should be).
-- Run it as sa on a disposable container (lab/run-lab.sh does this).
SET NOCOUNT ON;
USE master;
GO
IF DB_ID('StateOffline') IS NOT NULL OR DB_ID('StateSingle') IS NOT NULL OR DB_ID('StateOnline') IS NOT NULL
  THROW 50040, 'seed-dbstate: already seeded; run it once on a fresh lab container.', 1;
GO
CREATE DATABASE StateOffline;
CREATE DATABASE StateSingle;
CREATE DATABASE StateOnline;
GO
ALTER DATABASE StateOffline SET RECOVERY SIMPLE;
ALTER DATABASE StateSingle SET RECOVERY SIMPLE;
ALTER DATABASE StateOnline SET RECOVERY SIMPLE;
GO
ALTER DATABASE StateOffline SET OFFLINE WITH NO_WAIT;
GO
ALTER DATABASE StateSingle SET SINGLE_USER WITH NO_WAIT;
GO
-- Fail loudly if the fixture is not what lab/assert-dbstate.py expects.
IF (SELECT state FROM sys.databases WHERE name = N'StateOffline') <> 6
  THROW 50041, 'seed-dbstate: StateOffline is not OFFLINE.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.databases WHERE name = N'StateSingle' AND state = 0 AND user_access = 1)
  THROW 50042, 'seed-dbstate: StateSingle is not ONLINE and SINGLE_USER.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.databases WHERE name = N'StateOnline' AND state = 0 AND user_access = 0)
  THROW 50043, 'seed-dbstate: StateOnline is not ONLINE and MULTI_USER.', 1;
IF EXISTS (SELECT 1 FROM sys.databases WHERE (state <> 0 OR user_access <> 0)
           AND name NOT IN (N'StateOffline', N'StateSingle'))
  THROW 50044, 'seed-dbstate: another database is not ONLINE or not MULTI_USER.', 1;
PRINT 'seed-dbstate: StateOffline (OFFLINE), StateSingle (SINGLE_USER) planted; StateOnline control';
GO
