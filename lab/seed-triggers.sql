-- LAB ONLY. Never run this on a real server.
-- Plants server-level triggers for S44 (enabled logon triggers) and S45 (enabled server DDL
-- triggers):
--   lab_logon_allow     enabled LOGON trigger whose body only sets NOCOUNT: it never rolls back,
--                       never errors and touches no table, so it cannot block any login (sa
--                       and hc_reader included)                          -> S44 lists exactly this
--   lab_ddl_createdb    enabled DDL trigger FOR CREATE_DATABASE, same no-op body
--                                                                       -> S45 lists exactly this
--   lab_logon_disabled  LOGON trigger created DISABLED (same no-op body) -> listed by neither
-- Run it as sa on a disposable container (lab/run-lab.sh does this), after every seed that
-- creates a database and before grant-reader.sql. Each as_sa call after this one is a fresh
-- sa login, so the rest of the lab also proves the logon trigger lets logins through.
SET NOCOUNT ON;
USE master;
GO
IF EXISTS (SELECT 1 FROM sys.server_triggers)
  THROW 50080, 'seed-triggers: server triggers already exist; run it once on a fresh lab container.', 1;
GO
CREATE TRIGGER lab_logon_disabled ON ALL SERVER FOR LOGON AS BEGIN SET NOCOUNT ON; END;
GO
DISABLE TRIGGER lab_logon_disabled ON ALL SERVER;
GO
CREATE TRIGGER lab_logon_allow ON ALL SERVER FOR LOGON AS BEGIN SET NOCOUNT ON; END;
GO
CREATE TRIGGER lab_ddl_createdb ON ALL SERVER FOR CREATE_DATABASE AS BEGIN SET NOCOUNT ON; END;
GO
-- Fail loudly if the fixture is not what lab/assert-triggers.py expects.
IF (SELECT COUNT(*) FROM sys.server_triggers) <> 3
  THROW 50081, 'seed-triggers: expected exactly three server triggers.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.server_triggers t JOIN sys.server_trigger_events e ON e.object_id = t.object_id
               WHERE t.name = N'lab_logon_allow' AND t.is_disabled = 0 AND e.type_desc = 'LOGON')
  THROW 50082, 'seed-triggers: lab_logon_allow is not an enabled LOGON trigger.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.server_triggers t JOIN sys.server_trigger_events e ON e.object_id = t.object_id
               WHERE t.name = N'lab_ddl_createdb' AND t.is_disabled = 0 AND e.type_desc = 'CREATE_DATABASE')
   OR (SELECT COUNT(*) FROM sys.server_trigger_events e JOIN sys.server_triggers t ON t.object_id = e.object_id
       WHERE t.name = N'lab_ddl_createdb') <> 1
  THROW 50083, 'seed-triggers: lab_ddl_createdb is not an enabled trigger on CREATE_DATABASE only.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.server_triggers t JOIN sys.server_trigger_events e ON e.object_id = t.object_id
               WHERE t.name = N'lab_logon_disabled' AND t.is_disabled = 1 AND e.type_desc = 'LOGON')
  THROW 50084, 'seed-triggers: lab_logon_disabled is not a disabled LOGON trigger (no negative control).', 1;
PRINT 'seed-triggers: lab_logon_allow and lab_ddl_createdb planted; lab_logon_disabled is the control';
GO
