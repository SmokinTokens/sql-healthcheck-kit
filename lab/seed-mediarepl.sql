-- LAB ONLY. Never run this on a real server.
-- Plants the S70 (max text repl size, media retention) fixture on a throwaway container:
--   'max text repl size (B)' = -1 (dynamic) -> S70 lists one 'max text repl size (B)' row,
--     -1 (no limit) in use and configured;
--   'media retention' = 7 (advanced, dynamic) -> one 'media retention' row, 7 in use and configured.
-- media retention only sets the expiration of backup sets written afterwards without RETAINDAYS or
-- EXPIREDATE. Every lab BACKUP ... WITH INIT (seed-demo.sql, seed-tlog.sql, seed-certs.sql) runs before
-- this seed and no later lab step writes a backup, so it can never stop a lab backup.
-- max text repl size -1 only lifts the LOB size limit for transactional replication and change data
-- capture (seed-cdc.sql runs later); it stops nothing.
-- The pending and not-judged branches are proven offline only.
-- This seed changes no other option: it needs 'show advanced options' already 1 in use and configured
-- (earlier lab seeds such as seed-workers.sql turn it on), and it refuses to run while any dynamic
-- option has a configured value waiting (this seed's own RECONFIGURE would apply it as a side effect).
-- RECONFIGURE clears the plan cache, so lab/run-lab.sh runs this BEFORE seed-plancache.sql.
-- lab/run-lab.sh then reads the two options as sa, and lab/assert-mediarepl.py predicts every column
-- of the reader's S70 rows from that read.
-- Run it as sa on a disposable container (lab/run-lab.sh does this).
SET NOCOUNT ON;
USE master;
GO
-- Fresh-container guard: both options at their defaults (65536 and 0), in use and configured.
IF NOT EXISTS (SELECT 1 FROM sys.configurations WHERE name = 'max text repl size (B)'
               AND CAST(value AS bigint) = 65536 AND CAST(value_in_use AS bigint) = 65536)
  THROW 50254, 'seed-mediarepl: max text repl size (B) is not the default 65536 before seeding; run it once on a fresh lab container.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.configurations WHERE name = 'media retention'
               AND CAST(value AS bigint) = 0 AND CAST(value_in_use AS bigint) = 0)
  THROW 50255, 'seed-mediarepl: media retention is not the default 0 before seeding; run it once on a fresh lab container.', 1;
-- Both values must be 1: a configured 0 still waiting would be applied by this seed's RECONFIGURE,
-- which would turn advanced options off as a side effect.
IF NOT EXISTS (SELECT 1 FROM sys.configurations
               WHERE name = 'show advanced options' AND CAST(value_in_use AS int) = 1
                 AND CAST(value AS int) = 1)
  THROW 50256, 'seed-mediarepl: show advanced options is not 1 in use and configured; run the earlier lab seeds first.', 1;
-- No dynamic option may have a change waiting: this seed's RECONFIGURE would apply it too.
-- (min server memory configured 0 may show 8 or 16 in use with nothing waiting: Microsoft Learn.)
IF NOT EXISTS (SELECT 1 WHERE NOT EXISTS (SELECT 1 FROM sys.configurations
               WHERE CAST(is_dynamic AS int) = 1 AND CAST(value AS bigint) <> CAST(value_in_use AS bigint)
                 AND NOT (name = 'min server memory (MB)' AND CAST(value AS bigint) = 0
                          AND CAST(value_in_use AS bigint) IN (8, 16))))
  THROW 50257, 'seed-mediarepl: a dynamic option has a configured value waiting for RECONFIGURE, which this seed would apply.', 1;
GO
EXEC sp_configure 'max text repl size', -1;
EXEC sp_configure 'media retention', 7;
RECONFIGURE;
GO
-- Fail loudly if the fixture is not what lab/assert-mediarepl.py expects: each option in use and
-- configured at the planted value, and dynamic.
IF NOT EXISTS (SELECT 1 FROM sys.configurations WHERE name = 'max text repl size (B)'
               AND CAST(value_in_use AS bigint) = -1 AND CAST(value AS bigint) = -1
               AND CAST(is_dynamic AS int) = 1)
  THROW 50258, 'seed-mediarepl: max text repl size (B) is not -1 in use and configured, or not dynamic.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.configurations WHERE name = 'media retention'
               AND CAST(value_in_use AS bigint) = 7 AND CAST(value AS bigint) = 7
               AND CAST(is_dynamic AS int) = 1)
  THROW 50259, 'seed-mediarepl: media retention is not 7 in use and configured, or not dynamic.', 1;
PRINT 'seed-mediarepl: max text repl size -1 and media retention 7 in use and configured';
GO
