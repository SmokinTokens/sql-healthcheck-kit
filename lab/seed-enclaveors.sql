-- LAB ONLY. Never run this on a real server.
-- Plants the S75 (column encryption enclave type, openrowset auto_create_statistics) fixture on a
-- throwaway container:
--   'openrowset auto_create_statistics' = 0 (new installs report 1) -> S75 lists one row for it.
-- No Microsoft Learn page documents this option, so whether it is dynamic is read from is_dynamic:
-- after RECONFIGURE a dynamic option shows 0 in use; a static one keeps 1 in use, pending a restart.
-- lab/assert-enclaveors.py accepts exactly those two shapes and predicts the rows from sa's own read.
-- No OPENROWSET query and no external data source exist in the lab, so the change affects nothing else.
-- 'column encryption enclave type' is a control and is never set: Learn says it is Windows only and
-- needs a restart, and the lab image is Linux. It must be absent or 0 (in use and configured) before
-- and after; its listed branch is proven offline only.
-- This seed changes no other option: it needs 'show advanced options' already 1 in use and configured
-- (earlier lab seeds such as seed-workers.sql turn it on), and it refuses to run while any dynamic
-- option has a configured value waiting (this seed's own RECONFIGURE would apply it as a side effect).
-- If this build has no 'openrowset auto_create_statistics' row, or sp_configure refuses 0, the seed
-- fails loudly here; the Lead then removes this seed from lab/run-lab.sh and proves the listed branch
-- offline only (see README).
-- RECONFIGURE clears the plan cache, so lab/run-lab.sh runs this BEFORE seed-plancache.sql, and BEFORE
-- seed-numaph.sql (no seed after seed-numaph may run RECONFIGURE: it would touch its pending soft-NUMA).
-- Run it as sa on a disposable container (lab/run-lab.sh does this).
SET NOCOUNT ON;
USE master;
GO
-- Fresh-container guard: one openrowset auto_create_statistics row, 1 in use and configured, range 0-1.
IF (SELECT COUNT(*) FROM sys.configurations WHERE name = 'openrowset auto_create_statistics') <> 1
 OR NOT EXISTS (SELECT 1 FROM sys.configurations WHERE name = 'openrowset auto_create_statistics'
               AND CAST(value AS bigint) = 1 AND CAST(value_in_use AS bigint) = 1
               AND CAST(is_dynamic AS int) IN (0, 1)
               AND CAST(minimum AS bigint) <= 0 AND CAST(maximum AS bigint) >= 1)
  THROW 50300, 'seed-enclaveors: openrowset auto_create_statistics is not one row at 1 in use and configured; use a fresh lab container.', 1;
-- The column encryption enclave type control: absent, or 0 in use and configured.
IF EXISTS (SELECT 1 FROM sys.configurations WHERE name = 'column encryption enclave type'
           AND (CAST(value AS bigint) <> 0 OR CAST(value_in_use AS bigint) <> 0))
  THROW 50301, 'seed-enclaveors: column encryption enclave type is not 0 before seeding; use a fresh lab container.', 1;
-- Both values must be 1: a configured 0 still waiting would be applied by this seed's RECONFIGURE,
-- which would turn advanced options off as a side effect.
IF NOT EXISTS (SELECT 1 FROM sys.configurations
               WHERE name = 'show advanced options' AND CAST(value_in_use AS int) = 1
                 AND CAST(value AS int) = 1)
  THROW 50302, 'seed-enclaveors: show advanced options is not 1 in use and configured; run the earlier lab seeds first.', 1;
-- No dynamic option may have a change waiting: this seed's RECONFIGURE would apply it too.
-- (min server memory configured 0 may show 8 or 16 in use with nothing waiting: Microsoft Learn.)
IF NOT EXISTS (SELECT 1 WHERE NOT EXISTS (SELECT 1 FROM sys.configurations
               WHERE CAST(is_dynamic AS int) = 1 AND CAST(value AS bigint) <> CAST(value_in_use AS bigint)
                 AND NOT (name = 'min server memory (MB)' AND CAST(value AS bigint) = 0
                          AND CAST(value_in_use AS bigint) IN (8, 16))))
  THROW 50303, 'seed-enclaveors: a dynamic option has a configured value waiting for RECONFIGURE, which this seed would apply.', 1;
GO
EXEC sp_configure 'openrowset auto_create_statistics', 0;
RECONFIGURE;
GO
-- Fail loudly if the fixture is not what lab/assert-enclaveors.py expects: configured 0, and 0 in use too
-- when the option is dynamic (a static option keeps 1 in use).
IF NOT EXISTS (SELECT 1 FROM sys.configurations WHERE name = 'openrowset auto_create_statistics'
               AND CAST(value AS bigint) = 0
               AND ((CAST(is_dynamic AS int) = 1 AND CAST(value_in_use AS bigint) = 0)
                 OR (CAST(is_dynamic AS int) = 0 AND CAST(value_in_use AS bigint) = 1)))
  THROW 50304, 'seed-enclaveors: openrowset auto_create_statistics is not 0 configured (and in use when dynamic).', 1;
IF EXISTS (SELECT 1 FROM sys.configurations WHERE name = 'column encryption enclave type'
           AND (CAST(value AS bigint) <> 0 OR CAST(value_in_use AS bigint) <> 0))
  THROW 50305, 'seed-enclaveors: column encryption enclave type changed while seeding; it must stay 0 as a control.', 1;
PRINT 'seed-enclaveors: openrowset auto_create_statistics 0 configured; column encryption enclave type left as the control';
GO
