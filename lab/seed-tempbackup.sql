-- LAB ONLY. Never run this on a real server.
-- Proof 48: configure memory-optimized tempdb metadata 1 but do not restart: static 0 stays in use.
-- This seed runs before seed-numaph and seed-plancache. It does not run RECONFIGURE.
-- Backup compression algorithm is an untouched baseline control, 0 or 1 as the image reports.
-- Never try QAT or change the algorithm on Linux without real capability evidence. All nonbaseline
-- algorithm and algorithm-pending branches remain offline only. No backup is taken by this seed.
SET NOCOUNT ON;
USE master;
-- Required single valid static tempdb option, initially 0/0, range from its own row.
IF NOT EXISTS (SELECT 1 FROM sys.configurations WHERE name = 'tempdb metadata memory-optimized'
               AND CAST(value AS bigint) = 0 AND CAST(value_in_use AS bigint) = 0
               AND CAST(is_dynamic AS int) = 0
               AND CAST(minimum AS bigint) <= 0 AND CAST(maximum AS bigint) >= 1)
 OR (SELECT COUNT(*) FROM sys.configurations WHERE name = 'tempdb metadata memory-optimized') <> 1
  THROW 50290, 'seed-tempbackup: tempdb metadata is not one valid static default 0/0 row; use a fresh lab.', 1;
-- The baseline can be 0 or 1; 1 is default MS_XPRESS, not a risky nondefault.
IF NOT EXISTS (SELECT 1 FROM sys.configurations WHERE name = 'backup compression algorithm'
               AND CAST(value AS bigint) = CAST(value_in_use AS bigint)
               AND CAST(value AS bigint) IN (0, 1) AND CAST(is_dynamic AS int) IN (0, 1)
               AND CAST(value AS bigint) BETWEEN CAST(minimum AS bigint) AND CAST(maximum AS bigint))
 OR (SELECT COUNT(*) FROM sys.configurations WHERE name = 'backup compression algorithm') <> 1
  THROW 50291, 'seed-tempbackup: backup compression algorithm must be a single valid unchanged baseline 0 or 1.', 1;
-- Earlier seeds enable advanced options. Refuse even a pending zero.
IF NOT EXISTS (SELECT 1 FROM sys.configurations WHERE name = 'show advanced options'
               AND CAST(value AS bigint) = 1 AND CAST(value_in_use AS bigint) = 1)
  THROW 50292, 'seed-tempbackup: show advanced options must already be 1 configured and in use.', 1;
-- Later seed-numaph applies dynamic changes: do not introduce or carry one unintentionally.
-- min server memory 0 configured with 8 or 16 in use is the documented normal exception.
IF NOT EXISTS (SELECT 1 WHERE NOT EXISTS (SELECT 1 FROM sys.configurations
               WHERE CAST(is_dynamic AS int) = 1 AND CAST(value AS bigint) <> CAST(value_in_use AS bigint)
                 AND NOT (name = 'min server memory (MB)' AND CAST(value AS bigint) = 0
                          AND CAST(value_in_use AS bigint) IN (8, 16))))
  THROW 50293, 'seed-tempbackup: another dynamic option has a pending change.', 1;
DECLARE @baseline bigint = (SELECT CAST(value AS bigint) FROM sys.configurations
                             WHERE name = 'backup compression algorithm');
EXEC sp_configure 'tempdb metadata memory-optimized', 1;
-- Fail unless the actual planted pending shape exists (no restart).
IF NOT EXISTS (SELECT 1 FROM sys.configurations WHERE name = 'tempdb metadata memory-optimized'
               AND CAST(value AS bigint) = 1 AND CAST(value_in_use AS bigint) = 0
               AND CAST(is_dynamic AS int) = 0)
  THROW 50294, 'seed-tempbackup: expected tempdb metadata 1 configured, 0 in use, static.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.configurations WHERE name = 'backup compression algorithm'
               AND CAST(value AS bigint) = @baseline AND CAST(value_in_use AS bigint) = @baseline)
  THROW 50295, 'seed-tempbackup: backup compression algorithm changed unexpectedly.', 1;
PRINT 'seed-tempbackup: tempdb metadata 1 configured, 0 in use; backup algorithm left at baseline';
GO
