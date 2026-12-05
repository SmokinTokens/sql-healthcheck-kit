-- LAB ONLY. Never run this on a real server; use a fresh disposable Linux container.
-- S46 positive control: one enabled, STARTED, unfiltered file audit with an enabled
-- FAILED_LOGIN_GROUP specification. The second audit stays disabled (negative control).
-- Both targets have bounded file size and rollover. No audit file is read, and this
-- fixture does not prove persisted events. No deliberate failed login is generated.
SET NOCOUNT ON;
USE master;
GO
IF EXISTS (SELECT 1 FROM sys.server_audits)
   OR EXISTS (SELECT 1 FROM sys.server_audit_specifications)
  THROW 50090, 'seed-audits: audits already exist; use a fresh lab container.', 1;
GO
CREATE SERVER AUDIT lab_s46_started
TO FILE (FILEPATH = N'/var/opt/mssql/data/', MAXSIZE = 2 MB,
         MAX_ROLLOVER_FILES = 2, RESERVE_DISK_SPACE = OFF)
WITH (QUEUE_DELAY = 1000, ON_FAILURE = CONTINUE);
GO
CREATE SERVER AUDIT SPECIFICATION lab_s46_failed_logins
FOR SERVER AUDIT lab_s46_started
ADD (FAILED_LOGIN_GROUP)
WITH (STATE = ON);
GO
CREATE SERVER AUDIT lab_s46_disabled
TO FILE (FILEPATH = N'/var/opt/mssql/data/', MAXSIZE = 2 MB,
         MAX_ROLLOVER_FILES = 2, RESERVE_DISK_SPACE = OFF)
WITH (QUEUE_DELAY = 1000, ON_FAILURE = CONTINUE);
GO
CREATE SERVER AUDIT SPECIFICATION lab_s46_disabled_logins
FOR SERVER AUDIT lab_s46_disabled
ADD (FAILED_LOGIN_GROUP)
WITH (STATE = ON);
GO
ALTER SERVER AUDIT lab_s46_started WITH (STATE = ON);
GO
-- Bounded metadata-only readiness check: a missing or failed runtime target fails the seed.
DECLARE @attempt int = 0;
WHILE NOT EXISTS (SELECT 1 FROM sys.server_audits a
                 JOIN sys.dm_server_audit_status r ON r.audit_id = a.audit_id
                 WHERE a.name = N'lab_s46_started' AND r.status_desc = N'STARTED')
      AND @attempt < 10
BEGIN
  WAITFOR DELAY '00:00:01';
  SET @attempt += 1;
END;
IF (SELECT COUNT(*) FROM sys.server_audits) <> 2
   OR (SELECT COUNT(*) FROM sys.server_audit_specifications) <> 2
  THROW 50091, 'seed-audits: expected exactly two audits and two specifications.', 1;
IF NOT EXISTS (
  SELECT 1 FROM sys.server_audits a
  JOIN sys.dm_server_audit_status r ON r.audit_id = a.audit_id
  JOIN sys.server_audit_specifications s ON s.audit_guid = a.audit_guid
  JOIN sys.server_audit_specification_details d ON d.server_specification_id = s.server_specification_id
  WHERE a.name = N'lab_s46_started' AND a.is_state_enabled = 1
    AND r.status_desc = N'STARTED' AND a.predicate IS NULL
    AND a.on_failure_desc = N'CONTINUE' AND s.name = N'lab_s46_failed_logins'
    AND s.is_state_enabled = 1 AND d.audit_action_name = N'FAILED_LOGIN_GROUP'
)
  THROW 50092, 'seed-audits: started unfiltered failed-login audit is not ready.', 1;
IF NOT EXISTS (
  SELECT 1 FROM sys.server_audits a
  JOIN sys.server_audit_specifications s ON s.audit_guid = a.audit_guid
  JOIN sys.server_audit_specification_details d ON d.server_specification_id = s.server_specification_id
  WHERE a.name = N'lab_s46_disabled' AND a.is_state_enabled = 0
    AND a.predicate IS NULL AND s.name = N'lab_s46_disabled_logins'
    AND s.is_state_enabled = 1 AND d.audit_action_name = N'FAILED_LOGIN_GROUP'
)
   OR EXISTS (SELECT 1 FROM sys.server_audits a
              JOIN sys.dm_server_audit_status r ON r.audit_id = a.audit_id
              WHERE a.name = N'lab_s46_disabled' AND r.status_desc = N'STARTED')
  THROW 50093, 'seed-audits: disabled audit control is not as planted.', 1;
IF (SELECT COUNT(*) FROM sys.server_file_audits
    WHERE name IN (N'lab_s46_started', N'lab_s46_disabled')
      AND log_file_path = N'/var/opt/mssql/data/'
      AND max_file_size = 2 AND max_rollover_files = 2 AND reserve_disk_space = 0) <> 2
  THROW 50094, 'seed-audits: expected two bounded file targets in the lab data directory.', 1;
PRINT 'seed-audits: started unfiltered failed-login audit and disabled audit control ready; metadata/runtime status only';
GO
