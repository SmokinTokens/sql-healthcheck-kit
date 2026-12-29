-- LAB ONLY. Never run this on a real server.
-- Plants linked server login mappings for S43. Creating a linked server does not connect to
-- it, and nothing here queries through the links.
--   LabLinkFixed    catch-all mapping (@locallogin NULL) to the fixed remote login
--                   lab_link_remote, rpc out on   -> S43 lists exactly this one
--   LabLinkSelf     default catch-all mapping, own credentials (@useself TRUE) -> not listed
--   LabLinkPerLogin catch-all removed, one per-login fixed mapping for lab_link_local
--                   -> not listed (only the catch-all mapping counts)
-- lab_link_remote and lab_link_local are disabled logins with no permissions. The remote
-- password is random, generated here, never printed, and is not readable from any catalog view.
-- Run it as sa on a disposable container (lab/run-lab.sh does this).
SET NOCOUNT ON;
USE master;
GO
IF EXISTS (SELECT 1 FROM sys.servers WHERE server_id > 0)
  THROW 50070, 'seed-linked: linked or remote servers already exist; run it once on a fresh lab container.', 1;
IF EXISTS (SELECT 1 FROM sys.server_principals WHERE name IN (N'lab_link_remote', N'lab_link_local'))
  THROW 50071, 'seed-linked: lab_link_* logins already exist; run it once on a fresh lab container.', 1;
GO
DECLARE @pw sysname = CONCAT(N'Lab-', CONVERT(nvarchar(36), NEWID()), N'a9!');
DECLARE @create nvarchar(400) = N'CREATE LOGIN lab_link_remote WITH PASSWORD = ' + QUOTENAME(@pw, '''')
  + N', CHECK_POLICY = ON; ALTER LOGIN lab_link_remote DISABLE;';
EXEC (@create);
-- SQL Server 2017 on Linux refuses a linked server with MSOLEDBSQL (Msg 7222): SQLNCLI there only.
DECLARE @provider sysname = CASE WHEN CAST(SERVERPROPERTY('ProductMajorVersion') AS int) = 14 THEN N'SQLNCLI' ELSE N'MSOLEDBSQL' END;
EXEC master.dbo.sp_addlinkedserver @server = N'LabLinkFixed', @srvproduct = N'', @provider = @provider,
  @datasrc = N'localhost';
EXEC master.dbo.sp_droplinkedsrvlogin @rmtsrvname = N'LabLinkFixed', @locallogin = NULL;
EXEC master.dbo.sp_addlinkedsrvlogin @rmtsrvname = N'LabLinkFixed', @useself = N'FALSE', @locallogin = NULL,
  @rmtuser = N'lab_link_remote', @rmtpassword = @pw;
EXEC master.dbo.sp_serveroption @server = N'LabLinkFixed', @optname = N'rpc out', @optvalue = N'true';
EXEC master.dbo.sp_serveroption @server = N'LabLinkFixed', @optname = N'data access', @optvalue = N'true';
GO
DECLARE @provider sysname = CASE WHEN CAST(SERVERPROPERTY('ProductMajorVersion') AS int) = 14 THEN N'SQLNCLI' ELSE N'MSOLEDBSQL' END;
EXEC master.dbo.sp_addlinkedserver @server = N'LabLinkSelf', @srvproduct = N'', @provider = @provider,
  @datasrc = N'localhost';
GO
DECLARE @pw sysname = CONCAT(N'Lab-', CONVERT(nvarchar(36), NEWID()), N'a9!');
DECLARE @create nvarchar(400) = N'CREATE LOGIN lab_link_local WITH PASSWORD = ' + QUOTENAME(@pw, '''')
  + N', CHECK_POLICY = ON; ALTER LOGIN lab_link_local DISABLE;';
EXEC (@create);
DECLARE @provider sysname = CASE WHEN CAST(SERVERPROPERTY('ProductMajorVersion') AS int) = 14 THEN N'SQLNCLI' ELSE N'MSOLEDBSQL' END;
EXEC master.dbo.sp_addlinkedserver @server = N'LabLinkPerLogin', @srvproduct = N'', @provider = @provider,
  @datasrc = N'localhost';
EXEC master.dbo.sp_droplinkedsrvlogin @rmtsrvname = N'LabLinkPerLogin', @locallogin = NULL;
EXEC master.dbo.sp_addlinkedsrvlogin @rmtsrvname = N'LabLinkPerLogin', @useself = N'FALSE',
  @locallogin = N'lab_link_local', @rmtuser = N'lab_link_remote', @rmtpassword = @pw;
GO
-- Fail loudly if the fixture is not what lab/assert-linked.py expects.
IF (SELECT COUNT(*) FROM sys.servers s JOIN sys.linked_logins l ON l.server_id = s.server_id
    WHERE s.is_linked = 1 AND s.server_id > 0 AND l.local_principal_id = 0
      AND l.uses_self_credential = 0 AND l.remote_name IS NOT NULL) <> 1
  THROW 50072, 'seed-linked: expected exactly one catch-all fixed remote login mapping.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.servers s JOIN sys.linked_logins l ON l.server_id = s.server_id
               WHERE s.name = N'LabLinkFixed' AND l.local_principal_id = 0 AND l.uses_self_credential = 0
                 AND l.remote_name = N'lab_link_remote' AND s.is_rpc_out_enabled = 1
                 AND s.is_data_access_enabled = 1)
  THROW 50073, 'seed-linked: LabLinkFixed catch-all mapping, rpc out or data access is not as planted.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.servers s JOIN sys.linked_logins l ON l.server_id = s.server_id
               WHERE s.name = N'LabLinkSelf' AND l.local_principal_id = 0 AND l.uses_self_credential = 1)
  THROW 50074, 'seed-linked: LabLinkSelf has no self-credential catch-all mapping (no negative control).', 1;
IF NOT EXISTS (SELECT 1 FROM sys.servers s JOIN sys.linked_logins l ON l.server_id = s.server_id
               JOIN sys.server_principals p ON p.principal_id = l.local_principal_id
               WHERE s.name = N'LabLinkPerLogin' AND p.name = N'lab_link_local' AND l.uses_self_credential = 0)
   OR EXISTS (SELECT 1 FROM sys.servers s JOIN sys.linked_logins l ON l.server_id = s.server_id
              WHERE s.name = N'LabLinkPerLogin' AND l.local_principal_id = 0)
  THROW 50075, 'seed-linked: LabLinkPerLogin is not a per-login-only mapping (no negative control).', 1;
PRINT 'seed-linked: LabLinkFixed catch-all fixed mapping planted; LabLinkSelf and LabLinkPerLogin are controls';
GO
