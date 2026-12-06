-- LAB ONLY. Never run this on a real server.
-- Plants the S64 (server tuning options away from their defaults) fixture on a throwaway container:
--   'network packet size (B)' = 8192 (dynamic, so in use after RECONFIGURE)
--     -> S64 lists one 'network packet size (B)' row, 8192 in use and configured;
--   'user connections' = 500 configured (static, and the lab never restarts, so the default 0
--     stays in use) -> S64 lists one 'user connections' row waiting for a service restart.
-- query governor cost limit, query wait, min memory per query and index create memory stay at
-- their defaults: they are the negative controls, and their branches are proven offline only.
-- These options are advanced options. This seed changes no other option: it needs
-- 'show advanced options' already 1 in use and configured (earlier lab seeds such as
-- seed-workers.sql turn it on) and fails loudly otherwise.
-- RECONFIGURE clears the plan cache, so lab/run-lab.sh runs this BEFORE seed-plancache.sql.
-- lab/run-lab.sh then reads the six options as sa, and lab/assert-tuning.py predicts every column
-- of the reader's S64 rows from that read.
-- Run it as sa on a disposable container (lab/run-lab.sh does this).
SET NOCOUNT ON;
USE master;
GO
IF EXISTS (SELECT 1 FROM sys.configurations
           WHERE name IN ('network packet size (B)', 'query governor cost limit', 'query wait (s)',
                          'min memory per query (KB)', 'index create memory (KB)', 'user connections')
             AND (CAST(value AS int) <> CAST(value_in_use AS int)
                  OR CAST(value_in_use AS int) <> CASE name WHEN 'network packet size (B)' THEN 4096
                       WHEN 'query wait (s)' THEN -1 WHEN 'min memory per query (KB)' THEN 1024 ELSE 0 END))
  THROW 50200, 'seed-tuning: an S64 option is not at its default before seeding; run it once on a fresh lab container.', 1;
-- Both values must be 1: a configured 0 still waiting would be applied by this seed's RECONFIGURE,
-- which would turn advanced options off as a side effect.
IF NOT EXISTS (SELECT 1 FROM sys.configurations
               WHERE name = 'show advanced options' AND CAST(value_in_use AS int) = 1
                 AND CAST(value AS int) = 1)
  THROW 50201, 'seed-tuning: show advanced options is not 1 in use and configured; run the earlier lab seeds first.', 1;
GO
EXEC sp_configure 'network packet size', 8192;
EXEC sp_configure 'user connections', 500;
RECONFIGURE;
GO
-- Fail loudly if the fixture is not what lab/assert-tuning.py expects: packet size 8192 in use and
-- configured, user connections 500 configured with the default 0 still in use (static option, no
-- restart), and the four controls at their defaults.
IF NOT EXISTS (SELECT 1 FROM sys.configurations WHERE name = 'network packet size (B)'
               AND CAST(value_in_use AS int) = 8192 AND CAST(value AS int) = 8192)
  THROW 50202, 'seed-tuning: network packet size (B) is not 8192 in use and configured.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.configurations WHERE name = 'user connections'
               AND CAST(value AS int) = 500 AND CAST(value_in_use AS int) = 0
               AND CAST(is_dynamic AS int) = 0)
  THROW 50203, 'seed-tuning: user connections is not 500 configured, 0 in use and static (a restart?).', 1;
IF EXISTS (SELECT 1 FROM sys.configurations
           WHERE name IN ('query governor cost limit', 'query wait (s)', 'min memory per query (KB)',
                          'index create memory (KB)')
             AND (CAST(value AS int) <> CAST(value_in_use AS int)
                  OR CAST(value_in_use AS int) <> CASE name WHEN 'query wait (s)' THEN -1
                       WHEN 'min memory per query (KB)' THEN 1024 ELSE 0 END))
  THROW 50204, 'seed-tuning: a control option moved away from its default.', 1;
PRINT 'seed-tuning: network packet size 8192; user connections 500 configured (0 in use until a restart); controls at default';
GO
