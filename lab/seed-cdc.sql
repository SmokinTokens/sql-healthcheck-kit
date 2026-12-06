-- LAB ONLY. Never run this on a real server.
-- Plants the S61 (change data capture and replication markers) fixture on a throwaway container:
--   CdcOn       EXEC sys.sp_cdc_enable_db (no table enabled)   -> S61 lists it (change data capture)
--   CdcControl  defaults (CDC off, not published) (control)    -> not listed
-- Only sys.sp_cdc_enable_db is run: no table is enabled for capture, so no capture or cleanup
-- job is created and SQL Server Agent (stopped in this container) is not needed. No server option
-- is changed (so the plan cache fixture is not cleared). Publication, merge publication and distribution database
-- flags need a configured distributor and are proven by offline tests only.
-- If sys.sp_cdc_enable_db fails here (edition, platform or Agent), this seed fails loudly
-- (sqlcmd -b stops on the error, and the gate below THROWs), so the lab never passes without it.
-- lab/run-lab.sh then reads every database's flags as sa, and lab/assert-cdc.py predicts every
-- column of the reader's S61 rows from that read.
-- sys.sp_cdc_enable_db also creates the Microsoft server trigger tr_MScdc_db_ddl_event (enabled,
-- on ALTER_DATABASE and DROP_DATABASE). So this seed runs AFTER seed-triggers.sql, whose
-- fresh-container guard refuses any existing server trigger, and the gate below checks that the
-- server then holds exactly the three lab triggers plus that one. S45 (enabled server-level DDL
-- triggers, context) lists it next to lab_ddl_createdb; lab/assert-triggers.py expects both.
-- Run it as sa on a disposable container (lab/run-lab.sh does this).
SET NOCOUNT ON;
USE master;
GO
IF DB_ID('CdcOn') IS NOT NULL OR DB_ID('CdcControl') IS NOT NULL
  THROW 50175, 'seed-cdc: already seeded; run it once on a fresh lab container.', 1;
-- seed-triggers.sql must already have run: exactly its three lab triggers, no CDC trigger yet.
IF (SELECT COUNT(*) FROM sys.server_triggers) <> 3
   OR (SELECT COUNT(*) FROM sys.server_triggers
       WHERE name IN (N'lab_logon_allow', N'lab_ddl_createdb', N'lab_logon_disabled')) <> 3
  THROW 50178, 'seed-cdc: expected exactly the three seed-triggers.sql triggers before CDC; run seed-triggers first.', 1;
GO
CREATE DATABASE CdcOn;
GO
CREATE DATABASE CdcControl;
GO
USE CdcOn;
GO
EXEC sys.sp_cdc_enable_db;
GO
USE master;
GO
-- Fail loudly if the fixture is not what lab/assert-cdc.py expects.
IF NOT EXISTS (SELECT 1 FROM sys.databases WHERE name = N'CdcOn' AND is_cdc_enabled = 1
               AND is_published = 0 AND is_merge_published = 0 AND is_distributor = 0)
  THROW 50176, 'seed-cdc: CdcOn is not CDC enabled (only); sys.sp_cdc_enable_db did not take effect.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.databases WHERE name = N'CdcControl' AND is_cdc_enabled = 0
               AND is_published = 0 AND is_merge_published = 0 AND is_distributor = 0)
  THROW 50177, 'seed-cdc: CdcControl is not at the defaults (CDC off, not published, not a distributor).', 1;
-- The Microsoft trigger CDC adds: exactly one new server trigger, tr_MScdc_db_ddl_event, an
-- enabled T-SQL trigger on ALTER_DATABASE and DROP_DATABASE only (what S45 and assert-triggers expect).
IF (SELECT COUNT(*) FROM sys.server_triggers) <> 4
   OR NOT EXISTS (SELECT 1 FROM sys.server_triggers WHERE name = N'tr_MScdc_db_ddl_event'
                  AND is_disabled = 0 AND type_desc = 'SQL_TRIGGER')
   OR (SELECT COUNT(*) FROM sys.server_trigger_events e JOIN sys.server_triggers t ON t.object_id = e.object_id
       WHERE t.name = N'tr_MScdc_db_ddl_event') <> 2
   OR (SELECT COUNT(*) FROM sys.server_trigger_events e JOIN sys.server_triggers t ON t.object_id = e.object_id
       WHERE t.name = N'tr_MScdc_db_ddl_event' AND e.type_desc IN ('ALTER_DATABASE', 'DROP_DATABASE')) <> 2
   OR EXISTS (SELECT 1 FROM sys.server_trigger_events e JOIN sys.server_triggers t ON t.object_id = e.object_id
              WHERE t.name = N'tr_MScdc_db_ddl_event' AND e.type_desc = 'LOGON')
  THROW 50179, 'seed-cdc: CDC did not add exactly tr_MScdc_db_ddl_event (enabled SQL_TRIGGER on ALTER_DATABASE and DROP_DATABASE).', 1;
PRINT 'seed-cdc: CdcOn CDC enabled, CdcControl defaults (control); CDC added tr_MScdc_db_ddl_event';
GO
