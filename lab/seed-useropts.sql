-- LAB ONLY. Never run this on a real server.
-- Plants the S67 (remote query timeout) fixture on a throwaway container:
--   'remote query timeout (s)' = 0 (dynamic) -> S67 lists one 'remote query timeout (s)' row,
--     0 in use and configured, concern low;
--   'user options' stays the default 0 (control) -> S67 lists no user options row.
-- The lab cannot plant a user options row: SQL Server refuses any 'user options' value other than 0
-- while the instance has contained databases (Msg 12830), and seed-contained.sql (S50) plants
-- ContainPartial. The user options branch (every bit, pending, not judged) is proven offline only.
-- remote query timeout 0 only stops this server's outgoing remote queries from timing out; the lab
-- sends none that could hang (the S43 linked servers are never queried).
-- The option is not an advanced option, and it is dynamic. This seed changes no other option:
-- it refuses to run while any dynamic option has a configured value waiting (this seed's own
-- RECONFIGURE would apply it as a side effect).
-- RECONFIGURE clears the plan cache, so lab/run-lab.sh runs this BEFORE seed-plancache.sql.
-- lab/run-lab.sh then reads both options as sa, and lab/assert-useropts.py predicts every column
-- of the reader's S67 rows from that read.
-- Run it as sa on a disposable container (lab/run-lab.sh does this).
SET NOCOUNT ON;
USE master;
GO
-- Fresh-container guard: user options 0 and remote query timeout 600 (the defaults), in use and
-- configured.
IF NOT EXISTS (SELECT 1 FROM sys.configurations WHERE name = 'user options'
               AND CAST(value AS bigint) = 0 AND CAST(value_in_use AS bigint) = 0)
  THROW 50227, 'seed-useropts: user options is not the default 0 before seeding; run it once on a fresh lab container.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.configurations WHERE name = 'remote query timeout (s)'
               AND CAST(value AS bigint) = 600 AND CAST(value_in_use AS bigint) = 600)
  THROW 50228, 'seed-useropts: remote query timeout (s) is not the default 600 before seeding; run it once on a fresh lab container.', 1;
-- Microsoft: remote server connections must be allowed before remote query timeout can be set.
IF NOT EXISTS (SELECT 1 FROM sys.configurations WHERE name = 'remote access'
               AND CAST(value_in_use AS int) = 1)
  THROW 50229, 'seed-useropts: remote access is not 1 in use; remote query timeout cannot be set.', 1;
-- No dynamic option may have a change waiting: this seed's RECONFIGURE would apply it too.
-- (min server memory configured 0 may show 8 or 16 in use with nothing waiting: Microsoft Learn.)
IF NOT EXISTS (SELECT 1 WHERE NOT EXISTS (SELECT 1 FROM sys.configurations
               WHERE CAST(is_dynamic AS int) = 1 AND CAST(value AS bigint) <> CAST(value_in_use AS bigint)
                 AND NOT (name = 'min server memory (MB)' AND CAST(value AS bigint) = 0
                          AND CAST(value_in_use AS bigint) IN (8, 16))))
  THROW 50230, 'seed-useropts: a dynamic option has a configured value waiting for RECONFIGURE, which this seed would apply.', 1;
GO
EXEC sp_configure 'remote query timeout', 0;
RECONFIGURE;
GO
-- Fail loudly if the fixture is not what lab/assert-useropts.py expects: user options still the
-- default 0 in use and configured (the control), remote query timeout 0 in use and configured,
-- both dynamic.
IF NOT EXISTS (SELECT 1 FROM sys.configurations WHERE name = 'user options'
               AND CAST(value_in_use AS bigint) = 0 AND CAST(value AS bigint) = 0
               AND CAST(is_dynamic AS int) = 1)
  THROW 50231, 'seed-useropts: user options is not the default 0 in use and configured, or not dynamic.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.configurations WHERE name = 'remote query timeout (s)'
               AND CAST(value_in_use AS bigint) = 0 AND CAST(value AS bigint) = 0
               AND CAST(is_dynamic AS int) = 1)
  THROW 50232, 'seed-useropts: remote query timeout (s) is not 0 in use and configured, or not dynamic.', 1;
PRINT 'seed-useropts: remote query timeout 0 in use and configured; user options left at 0 (control)';
GO
