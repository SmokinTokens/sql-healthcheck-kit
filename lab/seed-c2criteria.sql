-- LAB ONLY. Never run this on a real server.
-- S76 baseline controls only: NEVER enable C2 auditing or Common Criteria here.
-- There is no live capability evidence authorizing either unsafe option on this image.
-- Enabled, pending and not-judged branches have offline tests only.
-- No configuration changes, trace files, login triggers or restart are attempted.
-- A future live baseline proof compares every reader output column to sa's independent read.
SET NOCOUNT ON;
USE master;
GO
IF (SELECT COUNT(*) FROM sys.configurations WHERE name = 'c2 audit mode') <> 1
 OR (SELECT COUNT(*) FROM sys.configurations WHERE name = 'common criteria compliance enabled') <> 1
 OR (SELECT COUNT(*) FROM sys.configurations
     WHERE name IN ('c2 audit mode', 'common criteria compliance enabled')
      AND CAST(value AS bigint) = 0 AND CAST(value_in_use AS bigint) = 0
      AND CAST(is_dynamic AS int) = 0
      AND CAST(value AS bigint) BETWEEN CAST(minimum AS bigint) AND CAST(maximum AS bigint)
      AND CAST(value_in_use AS bigint) BETWEEN CAST(minimum AS bigint) AND CAST(maximum AS bigint)) <> 2
  THROW 50310, 'seed-c2criteria: both options must have one valid static unchanged off row; no option was changed.', 1;
PRINT 'seed-c2criteria: both options left off as controls; enabled/pending branches offline only';
GO
