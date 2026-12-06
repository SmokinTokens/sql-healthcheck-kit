-- LAB ONLY. Never run this on a real server.
-- Plants the S59 (delayed durability and legacy checkpoints) fixture on a throwaway container:
--   DurForced   DELAYED_DURABILITY = FORCED                -> S59 lists it (concern medium)
--   DurAllowed  DELAYED_DURABILITY = ALLOWED               -> S59 lists it (concern low)
--   LegacyCkpt  TARGET_RECOVERY_TIME = 0 SECONDS           -> S59 lists it (concern low)
--   DurControl  defaults (DISABLED, 60 seconds) (control)  -> not listed
-- No server option is changed. No table or transaction is created:
-- S59 reads settings only.
-- lab/run-lab.sh then reads every database's settings as sa, and lab/assert-durability.py
-- predicts every column of the reader's S59 rows from that read.
-- Run it as sa on a disposable container (lab/run-lab.sh does this).
SET NOCOUNT ON;
USE master;
GO
IF DB_ID('DurForced') IS NOT NULL OR DB_ID('DurAllowed') IS NOT NULL OR DB_ID('LegacyCkpt') IS NOT NULL
   OR DB_ID('DurControl') IS NOT NULL
  THROW 50160, 'seed-durability: already seeded; run it once on a fresh lab container.', 1;
GO
CREATE DATABASE DurForced;
GO
CREATE DATABASE DurAllowed;
GO
CREATE DATABASE LegacyCkpt;
GO
CREATE DATABASE DurControl;
GO
ALTER DATABASE DurForced SET DELAYED_DURABILITY = FORCED;
GO
ALTER DATABASE DurAllowed SET DELAYED_DURABILITY = ALLOWED;
GO
ALTER DATABASE LegacyCkpt SET TARGET_RECOVERY_TIME = 0 SECONDS;
GO
-- Fail loudly if the fixture is not what lab/assert-durability.py expects.
IF NOT EXISTS (SELECT 1 FROM sys.databases WHERE name = N'DurForced' AND delayed_durability = 2
               AND target_recovery_time_in_seconds = 60)
  THROW 50161, 'seed-durability: DurForced is not FORCED with a 60-second target.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.databases WHERE name = N'DurAllowed' AND delayed_durability = 1
               AND target_recovery_time_in_seconds = 60)
  THROW 50162, 'seed-durability: DurAllowed is not ALLOWED with a 60-second target.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.databases WHERE name = N'LegacyCkpt' AND delayed_durability = 0
               AND target_recovery_time_in_seconds = 0)
  THROW 50163, 'seed-durability: LegacyCkpt is not DISABLED with target recovery time 0.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.databases WHERE name = N'DurControl' AND delayed_durability = 0
               AND target_recovery_time_in_seconds = 60)
  THROW 50164, 'seed-durability: DurControl is not at the defaults (DISABLED, 60 seconds).', 1;
PRINT 'seed-durability: DurForced FORCED, DurAllowed ALLOWED, LegacyCkpt target 0, DurControl defaults (control)';
GO
