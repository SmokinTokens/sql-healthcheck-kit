-- LAB ONLY. Never run this on a real server.
-- Plants the S72 (ADR Cleaner Thread Count, ADR Preallocation Factor) fixture on a throwaway container:
--   'ADR Cleaner Thread Count' = 2 (advanced; default 1) -> S72 lists one 'ADR Cleaner Thread Count' row;
--   'ADR Preallocation Factor' = 8 (advanced; default 4) -> one 'ADR Preallocation Factor' row.
-- Both are expected to be dynamic, so RECONFIGURE puts them in use. If this SQL Server build reports
-- either option as static, the configured value stays pending (the default stays in use);
-- lab/assert-adr.py accepts exactly those two shapes and predicts the rows from sa's own read.
-- Neither value is unsafe on a lab container: two cleaner threads (the cleaner never uses more threads
-- than logical CPUs) and a preallocation of 8 chunks of persistent version store pages. No database is
-- created and accelerated database recovery is not turned on, so the adr_databases column is whatever
-- sa reads (0 on a fresh container); a nonzero count is proven offline only.
-- This seed changes no other option: it needs 'show advanced options' already 1 in use and configured
-- (earlier lab seeds such as seed-workers.sql turn it on), and it refuses to run while any dynamic
-- option has a configured value waiting (this seed's own RECONFIGURE would apply it as a side effect).
-- RECONFIGURE clears the plan cache, so lab/run-lab.sh runs this BEFORE seed-plancache.sql, and BEFORE
-- seed-numaph.sql (no seed after seed-numaph may run RECONFIGURE: it would touch its pending soft-NUMA).
-- lab/run-lab.sh then reads the two options and the ADR database count as sa, and lab/assert-adr.py
-- predicts every column of the reader's S72 rows from that read.
-- Run it as sa on a disposable container (lab/run-lab.sh does this).
SET NOCOUNT ON;
USE master;
GO
-- Fresh-container guard: both options at their defaults (1 and 4), in use and configured.
IF NOT EXISTS (SELECT 1 FROM sys.configurations WHERE name = 'ADR Cleaner Thread Count'
               AND CAST(value AS bigint) = 1 AND CAST(value_in_use AS bigint) = 1)
  THROW 50270, 'seed-adr: ADR Cleaner Thread Count is not the default 1 before seeding; run it once on a fresh lab container.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.configurations WHERE name = 'ADR Preallocation Factor'
               AND CAST(value AS bigint) = 4 AND CAST(value_in_use AS bigint) = 4)
  THROW 50271, 'seed-adr: ADR Preallocation Factor is not the default 4 before seeding; run it once on a fresh lab container.', 1;
-- Both values must be 1: a configured 0 still waiting would be applied by this seed's RECONFIGURE,
-- which would turn advanced options off as a side effect.
IF NOT EXISTS (SELECT 1 FROM sys.configurations
               WHERE name = 'show advanced options' AND CAST(value_in_use AS int) = 1
                 AND CAST(value AS int) = 1)
  THROW 50272, 'seed-adr: show advanced options is not 1 in use and configured; run the earlier lab seeds first.', 1;
-- No dynamic option may have a change waiting: this seed's RECONFIGURE would apply it too.
-- (min server memory configured 0 may show 8 or 16 in use with nothing waiting: Microsoft Learn.)
IF NOT EXISTS (SELECT 1 WHERE NOT EXISTS (SELECT 1 FROM sys.configurations
               WHERE CAST(is_dynamic AS int) = 1 AND CAST(value AS bigint) <> CAST(value_in_use AS bigint)
                 AND NOT (name = 'min server memory (MB)' AND CAST(value AS bigint) = 0
                          AND CAST(value_in_use AS bigint) IN (8, 16))))
  THROW 50273, 'seed-adr: a dynamic option has a configured value waiting for RECONFIGURE, which this seed would apply.', 1;
GO
EXEC sp_configure 'ADR Cleaner Thread Count', 2;
EXEC sp_configure 'ADR Preallocation Factor', 8;
RECONFIGURE;
GO
-- Fail loudly if the fixture is not what lab/assert-adr.py expects: each option configured to its
-- planted value, and in use too when it is dynamic (a static option keeps its default in use).
IF NOT EXISTS (SELECT 1 FROM sys.configurations WHERE name = 'ADR Cleaner Thread Count'
               AND CAST(value AS bigint) = 2
               AND ((CAST(is_dynamic AS int) = 1 AND CAST(value_in_use AS bigint) = 2)
                 OR (CAST(is_dynamic AS int) = 0 AND CAST(value_in_use AS bigint) = 1)))
  THROW 50274, 'seed-adr: ADR Cleaner Thread Count is not 2 configured (and in use when dynamic).', 1;
IF NOT EXISTS (SELECT 1 FROM sys.configurations WHERE name = 'ADR Preallocation Factor'
               AND CAST(value AS bigint) = 8
               AND ((CAST(is_dynamic AS int) = 1 AND CAST(value_in_use AS bigint) = 8)
                 OR (CAST(is_dynamic AS int) = 0 AND CAST(value_in_use AS bigint) = 4)))
  THROW 50275, 'seed-adr: ADR Preallocation Factor is not 8 configured (and in use when dynamic).', 1;
PRINT 'seed-adr: ADR Cleaner Thread Count 2 and ADR Preallocation Factor 8 configured';
GO
