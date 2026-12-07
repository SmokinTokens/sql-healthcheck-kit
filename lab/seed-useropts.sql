-- LAB ONLY. Never run this on a real server.
-- Plants the S67 (user options, remote query timeout) fixture on a throwaway container:
--   'user options' = 512 (NOCOUNT; dynamic, so in use once reconfigured) -> S67 lists one
--     'user options' row, 512 in use and configured, options NOCOUNT, concern medium;
--   'remote query timeout (s)' = 0 (dynamic) -> S67 lists one 'remote query timeout (s)' row,
--     0 in use and configured, concern low.
-- NOCOUNT is the only user option planted: it changes no query result, transaction or error
-- handling. Every later lab connection starts with NOCOUNT on, so sqlcmd prints no
-- "(N rows affected)" line: the kit's rows_of() then has no row count to cross-check (it still
-- parses the rows), and every sa read in lab/run-lab.sh already runs SET NOCOUNT ON. No lab
-- assert parses a row-count line. Other user options bits (ANSI_NULLS, QUOTED_IDENTIFIER,
-- XACT_ABORT, IMPLICIT_TRANSACTIONS ...) could change later seeds' behaviour and are proven
-- offline only.
-- remote query timeout 0 only stops this server's outgoing remote queries from timing out; the lab
-- sends none that could hang (the S43 linked servers are never queried).
-- Neither option is an advanced option, and both are dynamic. This seed changes no other option:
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
EXEC sp_configure 'user options', 512;
EXEC sp_configure 'remote query timeout', 0;
RECONFIGURE;
GO
-- Fail loudly if the fixture is not what lab/assert-useropts.py expects: both options in use and
-- configured at the planted values, and dynamic.
IF NOT EXISTS (SELECT 1 FROM sys.configurations WHERE name = 'user options'
               AND CAST(value_in_use AS bigint) = 512 AND CAST(value AS bigint) = 512
               AND CAST(is_dynamic AS int) = 1)
  THROW 50231, 'seed-useropts: user options is not 512 in use and configured, or not dynamic.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.configurations WHERE name = 'remote query timeout (s)'
               AND CAST(value_in_use AS bigint) = 0 AND CAST(value AS bigint) = 0
               AND CAST(is_dynamic AS int) = 1)
  THROW 50232, 'seed-useropts: remote query timeout (s) is not 0 in use and configured, or not dynamic.', 1;
PRINT 'seed-useropts: user options 512 (NOCOUNT) and remote query timeout 0 in use and configured';
GO
