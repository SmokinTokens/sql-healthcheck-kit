-- LAB ONLY. Never run this on a real server.
-- Plants an S38 defect in tempdb (tempdb data files differ in size or growth):
--   lab_s38_pct   a new tempdb data file of 24 MB with FILEGROWTH 10% (percent growth)
-- The container's own tempdb data files are left exactly as setup made them, so S38 must
-- list every tempdb data file with 'percent growth' (and 'sizes differ' / 'growth settings
-- differ' whenever the existing files are not 24 MB with 10% growth). The log is not touched.
-- lab/run-lab.sh then reads tempdb.sys.database_files as sa, and lab/assert-tempdb.py
-- predicts every column of the reader's S38 rows from that read.
-- ADD FILE on tempdb takes effect at once and lasts until the container is removed.
-- Run it as sa on a disposable container (lab/run-lab.sh does this).
SET NOCOUNT ON;
IF EXISTS (SELECT 1 FROM tempdb.sys.database_files WHERE name = N'lab_s38_pct')
  THROW 50050, 'seed-tempdb: lab_s38_pct already exists; use a fresh container.', 1;
DECLARE @p nvarchar(260) = (SELECT physical_name FROM tempdb.sys.database_files WHERE file_id = 1);
IF @p IS NULL OR CHARINDEX(N'/', @p) = 0
  THROW 50051, 'seed-tempdb: tempdb primary file path not found or not a Linux path.', 1;
DECLARE @dir nvarchar(260) = LEFT(@p, LEN(@p) - CHARINDEX(N'/', REVERSE(@p)) + 1);
DECLARE @sql nvarchar(max) = N'ALTER DATABASE tempdb ADD FILE (NAME = N''lab_s38_pct'', FILENAME = N'''
  + REPLACE(@dir, N'''', N'''''') + N'lab_s38_pct.ndf'', SIZE = 24MB, FILEGROWTH = 10%);';
EXEC (@sql);
IF NOT EXISTS (SELECT 1 FROM tempdb.sys.database_files
               WHERE name = N'lab_s38_pct' AND type = 0 AND is_percent_growth = 1 AND growth = 10)
  THROW 50052, 'seed-tempdb: lab_s38_pct was not added with 10% growth.', 1;
GO
