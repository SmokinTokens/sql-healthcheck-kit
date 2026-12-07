-- LAB ONLY. Never run this on a real server.
-- Plants the S73 (allow polybase export, hadoop connectivity) fixture on a throwaway container:
--   'allow polybase export' = 1 (default 0) -> S73 lists one 'allow polybase export' row.
-- Learn says the change takes effect at once (dynamic), so RECONFIGURE puts it in use. If this SQL
-- Server build reports the option as static, the configured 1 stays pending (0 stays in use);
-- lab/assert-polyexport.py accepts exactly those two shapes and predicts the rows from sa's own read.
-- The lab image has no PolyBase feature installed and no external data source is created, so no data
-- can actually be exported: the option only changes what sys.configurations shows. 'polybase enabled'
-- is not touched (S57 keeps it off as a control).
-- 'hadoop connectivity' is a control: Learn says Hadoop is no longer supported in PolyBase from SQL
-- Server 2022 and a change needs a service restart, so this seed never sets it. It must be absent or 0
-- (in use and configured) before and after; its listed branch is proven offline only.
-- This seed changes no other option: it needs 'show advanced options' already 1 in use and configured
-- (earlier lab seeds such as seed-workers.sql turn it on), and it refuses to run while any dynamic
-- option has a configured value waiting (this seed's own RECONFIGURE would apply it as a side effect).
-- If sp_configure refuses 'allow polybase export' on this image, the seed fails loudly here; the Lead
-- then removes this seed from lab/run-lab.sh and proves the listed branch offline only (see README).
-- RECONFIGURE clears the plan cache, so lab/run-lab.sh runs this BEFORE seed-plancache.sql, and BEFORE
-- seed-numaph.sql (no seed after seed-numaph may run RECONFIGURE: it would touch its pending soft-NUMA).
-- lab/run-lab.sh then reads the two options as sa, and lab/assert-polyexport.py predicts every column
-- of the reader's S73 rows from that read.
-- Run it as sa on a disposable container (lab/run-lab.sh does this).
SET NOCOUNT ON;
USE master;
GO
-- Fresh-container guard: allow polybase export is the default 0, in use and configured.
IF NOT EXISTS (SELECT 1 FROM sys.configurations WHERE name = 'allow polybase export'
               AND CAST(value AS bigint) = 0 AND CAST(value_in_use AS bigint) = 0)
  THROW 50280, 'seed-polyexport: allow polybase export is not the default 0 before seeding; run it once on a fresh lab container.', 1;
-- The hadoop connectivity control: absent, or 0 in use and configured.
IF EXISTS (SELECT 1 FROM sys.configurations WHERE name = 'hadoop connectivity'
           AND (CAST(value AS bigint) <> 0 OR CAST(value_in_use AS bigint) <> 0))
  THROW 50281, 'seed-polyexport: hadoop connectivity is not 0 before seeding; use a fresh lab container.', 1;
-- Both values must be 1: a configured 0 still waiting would be applied by this seed's RECONFIGURE,
-- which would turn advanced options off as a side effect.
IF NOT EXISTS (SELECT 1 FROM sys.configurations
               WHERE name = 'show advanced options' AND CAST(value_in_use AS int) = 1
                 AND CAST(value AS int) = 1)
  THROW 50282, 'seed-polyexport: show advanced options is not 1 in use and configured; run the earlier lab seeds first.', 1;
-- No dynamic option may have a change waiting: this seed's RECONFIGURE would apply it too.
-- (min server memory configured 0 may show 8 or 16 in use with nothing waiting: Microsoft Learn.)
IF NOT EXISTS (SELECT 1 WHERE NOT EXISTS (SELECT 1 FROM sys.configurations
               WHERE CAST(is_dynamic AS int) = 1 AND CAST(value AS bigint) <> CAST(value_in_use AS bigint)
                 AND NOT (name = 'min server memory (MB)' AND CAST(value AS bigint) = 0
                          AND CAST(value_in_use AS bigint) IN (8, 16))))
  THROW 50283, 'seed-polyexport: a dynamic option has a configured value waiting for RECONFIGURE, which this seed would apply.', 1;
GO
EXEC sp_configure 'allow polybase export', 1;
RECONFIGURE;
GO
-- Fail loudly if the fixture is not what lab/assert-polyexport.py expects: configured 1, and in use too
-- when the option is dynamic (a static option keeps the default 0 in use).
IF NOT EXISTS (SELECT 1 FROM sys.configurations WHERE name = 'allow polybase export'
               AND CAST(value AS bigint) = 1
               AND ((CAST(is_dynamic AS int) = 1 AND CAST(value_in_use AS bigint) = 1)
                 OR (CAST(is_dynamic AS int) = 0 AND CAST(value_in_use AS bigint) = 0)))
  THROW 50284, 'seed-polyexport: allow polybase export is not 1 configured (and in use when dynamic).', 1;
IF EXISTS (SELECT 1 FROM sys.configurations WHERE name = 'hadoop connectivity'
           AND (CAST(value AS bigint) <> 0 OR CAST(value_in_use AS bigint) <> 0))
  THROW 50285, 'seed-polyexport: hadoop connectivity changed while seeding; it must stay 0 as a control.', 1;
PRINT 'seed-polyexport: allow polybase export 1 configured; hadoop connectivity left as the control';
GO
