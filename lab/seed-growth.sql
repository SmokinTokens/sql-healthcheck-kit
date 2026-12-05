-- LAB ONLY. Never run this on a real server.
-- Builds GrowthSmall, a throwaway database for S48 (small fixed autogrowth on files of
-- 1 GB or more). Every file is created at its final size; nothing is written to it.
--   GrowthSmall      ROWS 1024 MB, FILEGROWTH 1 MB             -> S48 lists it
--   gs_63mb          ROWS 1024 MB, FILEGROWTH 63 MB            -> S48 lists it (just under 64 MB)
--   GrowthSmall_log  LOG  1024 MB, FILEGROWTH 1 MB             -> S48 lists it
--   gs_64mb          ROWS 1024 MB, FILEGROWTH 64 MB            -> not listed (64 MB is not under 64 MB)
--   gs_pct           ROWS 1024 MB, FILEGROWTH 10%              -> not listed (percent growth is S06)
--   gs_under         ROWS 1023 MB, FILEGROWTH 1 MB             -> not listed (under 1 GB)
--   gs_atmax         ROWS 1024 MB, MAXSIZE 1024 MB, 1 MB       -> not listed (already at max size)
--   gs_nogrow        ROWS 1024 MB, FILEGROWTH 0                -> not listed (no autogrow)
--   gs_log_atmax     LOG  1024 MB, MAXSIZE 1024 MB, 1 MB       -> not listed (log at its max size)
-- The 2 TB log limit with max_size -1 cannot be planted here (it needs a 2 TB log); that
-- branch has offline tests only. The files take about 9 GB in the container (the two logs,
-- 2 GB, are zero-filled when created); they go away with the container.
-- lab/run-lab.sh then reads sys.master_files as sa, and lab/assert-growth.py predicts every
-- column of the reader's S48 rows from that read (other lab files, e.g. LogSprawl's log,
-- are listed or not as the same rule says).
-- Run it as sa on a disposable container (lab/run-lab.sh does this).
SET NOCOUNT ON;
USE master;
GO
IF DB_ID('GrowthSmall') IS NOT NULL
  THROW 50100, 'seed-growth: already seeded; run it once on a fresh lab container.', 1;
GO
CREATE DATABASE GrowthSmall
ON PRIMARY
  (NAME = GrowthSmall, FILENAME = '/var/opt/mssql/data/GrowthSmall.mdf', SIZE = 1024MB, FILEGROWTH = 1MB),
  (NAME = gs_63mb, FILENAME = '/var/opt/mssql/data/GrowthSmall_63mb.ndf', SIZE = 1024MB, FILEGROWTH = 63MB),
  (NAME = gs_64mb, FILENAME = '/var/opt/mssql/data/GrowthSmall_64mb.ndf', SIZE = 1024MB, FILEGROWTH = 64MB),
  (NAME = gs_pct, FILENAME = '/var/opt/mssql/data/GrowthSmall_pct.ndf', SIZE = 1024MB, FILEGROWTH = 10%),
  (NAME = gs_under, FILENAME = '/var/opt/mssql/data/GrowthSmall_under.ndf', SIZE = 1023MB, FILEGROWTH = 1MB),
  (NAME = gs_atmax, FILENAME = '/var/opt/mssql/data/GrowthSmall_atmax.ndf', SIZE = 1024MB, MAXSIZE = 1024MB,
   FILEGROWTH = 1MB),
  (NAME = gs_nogrow, FILENAME = '/var/opt/mssql/data/GrowthSmall_nogrow.ndf', SIZE = 1024MB, FILEGROWTH = 0)
LOG ON
  (NAME = GrowthSmall_log, FILENAME = '/var/opt/mssql/data/GrowthSmall_log.ldf', SIZE = 1024MB, FILEGROWTH = 1MB),
  (NAME = gs_log_atmax, FILENAME = '/var/opt/mssql/data/GrowthSmall_log_atmax.ldf', SIZE = 1024MB,
   MAXSIZE = 1024MB, FILEGROWTH = 1MB);
GO
ALTER DATABASE GrowthSmall SET RECOVERY SIMPLE;
GO
-- Fail loudly if the fixture is not what lab/assert-growth.py expects
-- (size, max_size and growth are in 8 KB pages; 1024 MB = 131072, 1 MB = 128).
DECLARE @want TABLE (name sysname, type tinyint, size int, max_size int, growth int, pct bit);
INSERT @want VALUES
  (N'GrowthSmall', 0, 131072, -1, 128, 0),
  (N'gs_63mb', 0, 131072, -1, 8064, 0),
  (N'gs_64mb', 0, 131072, -1, 8192, 0),
  (N'gs_pct', 0, 131072, -1, 10, 1),
  (N'gs_under', 0, 130944, -1, 128, 0),
  (N'gs_atmax', 0, 131072, 131072, 128, 0),
  (N'gs_nogrow', 0, 131072, -1, 0, 0),
  (N'GrowthSmall_log', 1, 131072, NULL, 128, 0),
  (N'gs_log_atmax', 1, 131072, 131072, 128, 0);
IF (SELECT COUNT(*) FROM sys.master_files WHERE database_id = DB_ID('GrowthSmall')) <> 9
  THROW 50101, 'seed-growth: GrowthSmall does not have exactly 9 files.', 1;
IF EXISTS (SELECT 1 FROM @want w
           LEFT JOIN sys.master_files m ON m.database_id = DB_ID('GrowthSmall') AND m.name = w.name
           WHERE m.name IS NULL OR m.type <> w.type OR m.size <> w.size OR m.growth <> w.growth
              OR m.is_percent_growth <> w.pct
              OR (w.max_size IS NOT NULL AND m.max_size <> w.max_size))
  THROW 50102, 'seed-growth: a GrowthSmall file does not have its planted size, growth or max size.', 1;
-- The unlimited log must not be capped at its current size, or it would not be listed.
IF EXISTS (SELECT 1 FROM sys.master_files WHERE database_id = DB_ID('GrowthSmall')
           AND name = N'GrowthSmall_log' AND max_size <> -1 AND max_size <= size)
  THROW 50103, 'seed-growth: GrowthSmall_log is already at its max size.', 1;
PRINT 'seed-growth: GrowthSmall planted (3 files S48 should list, 6 controls)';
GO
