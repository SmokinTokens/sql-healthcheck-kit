-- LAB ONLY. Never run this on a real server.
-- Plants the S53 (startup procedures) fixture on a throwaway container:
--   master.dbo.lab_s53_startup   no-op procedure marked with sp_procoption 'startup' -> S53 lists it
--   master.dbo.lab_s53_plain     the same no-op procedure, not marked (control)       -> not listed
-- Both bodies only SET NOCOUNT ON: they read and write nothing and return no result set.
-- Marking the first startup procedure sets 'scan for startup procs' to configured 1 on its own
-- (Microsoft Learn); that option takes effect at the next service start, and the lab never
-- restarts, so the procedure never runs here.
-- lab/run-lab.sh then reads, as sa, the option and every startup procedure in master, and
-- lab/assert-startup.py predicts every column of the reader's S53 rows from that read.
-- Run it as sa on a disposable container (lab/run-lab.sh does this).
SET NOCOUNT ON;
USE master;
GO
IF OBJECT_ID(N'dbo.lab_s53_startup', N'P') IS NOT NULL OR OBJECT_ID(N'dbo.lab_s53_plain', N'P') IS NOT NULL
  THROW 50140, 'seed-startup: already seeded; run it once on a fresh lab container.', 1;
IF EXISTS (SELECT 1 FROM sys.procedures WHERE is_auto_executed = 1)
  THROW 50141, 'seed-startup: master already has a startup procedure before seeding.', 1;
GO
CREATE PROCEDURE dbo.lab_s53_startup AS BEGIN SET NOCOUNT ON; END;
GO
CREATE PROCEDURE dbo.lab_s53_plain AS BEGIN SET NOCOUNT ON; END;
GO
EXEC sys.sp_procoption @ProcName = N'dbo.lab_s53_startup', @OptionName = 'startup', @OptionValue = 'on';
GO
-- Fail loudly if the fixture is not what lab/assert-startup.py expects.
IF (SELECT COUNT(*) FROM sys.procedures WHERE is_auto_executed = 1) <> 1
  THROW 50142, 'seed-startup: expected exactly one startup procedure in master.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.procedures WHERE object_id = OBJECT_ID(N'dbo.lab_s53_startup') AND is_auto_executed = 1)
  THROW 50143, 'seed-startup: lab_s53_startup is not marked startup.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.procedures WHERE object_id = OBJECT_ID(N'dbo.lab_s53_plain') AND is_auto_executed = 0)
  THROW 50144, 'seed-startup: lab_s53_plain control is missing or marked startup.', 1;
PRINT 'seed-startup: lab_s53_startup marked startup, lab_s53_plain not (control)';
GO
