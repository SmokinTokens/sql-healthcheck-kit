-- LAB ONLY. Never run this on a real server.
-- Plants SQL Agent proxies in msdb for S49 (proxies for operating-system subsystems granted
-- to principals other than sysadmin). Nothing here runs a job or a job step.
--   lab_s49_cred      credential, identity lab_s49_identity, random secret (never printed)
--   LabProxyCmd       enabled, CmdExec + PowerShell, granted to the login lab_s49_user and
--                     the msdb role lab_s49_role (both listed), and to the fixed server role
--                     sysadmin (control, not listed). No grant to sa: SQL Server refuses to
--                     grant a proxy to a sysadmin member (members of sysadmin can use any
--                     proxy anyway), so the direct-member exclusion is proven offline only.
--   LabProxyNoGrant   enabled, CmdExec, no grantee                       -> not listed
--   LabProxyOff       DISABLED, CmdExec, granted to lab_s49_user         -> not listed
--   LabProxySnap      enabled, Snapshot (subsystem 4) only, granted to lab_s49_user -> not listed
-- lab_s49_user and lab_s49_identity are disabled logins with no permissions. lab_s49_identity
-- exists only so the credential identity resolves to a SID on Linux, where it is not a
-- Windows account.
-- SQL Server on Linux does not support the CmdExec or PowerShell Agent subsystems, and msdb
-- may not list them in syssubsystems there, so sp_grant_proxy_to_subsystem can refuse. Then
-- (LAB ONLY) the subsystem row is written straight into msdb.dbo.sysproxysubsystem: S49 reads
-- metadata only, so the planted row is what it must see; it proves nothing about running a step.
-- Run it as sa on a disposable container (lab/run-lab.sh does this).
SET NOCOUNT ON;
USE msdb;
GO
IF EXISTS (SELECT 1 FROM msdb.dbo.sysproxies)
  THROW 50080, 'seed-proxies: Agent proxies already exist; run it once on a fresh lab container.', 1;
IF EXISTS (SELECT 1 FROM sys.credentials WHERE name = N'lab_s49_cred')
   OR SUSER_ID(N'lab_s49_user') IS NOT NULL OR SUSER_ID(N'lab_s49_identity') IS NOT NULL
   OR DATABASE_PRINCIPAL_ID(N'lab_s49_role') IS NOT NULL
  THROW 50081, 'seed-proxies: lab_s49 objects already exist; run it once on a fresh lab container.', 1;
GO
DECLARE @pw sysname = CONCAT(N'Lab-', CONVERT(nvarchar(36), NEWID()), N'a9!');
DECLARE @pw2 sysname = CONCAT(N'Lab-', CONVERT(nvarchar(36), NEWID()), N'b8!');
DECLARE @secret sysname = CONCAT(N'Lab-', CONVERT(nvarchar(36), NEWID()), N'c7!');
DECLARE @create nvarchar(max) =
    N'CREATE LOGIN lab_s49_user WITH PASSWORD = ' + QUOTENAME(@pw, '''') + N', CHECK_POLICY = ON; '
  + N'ALTER LOGIN lab_s49_user DISABLE; '
  + N'CREATE LOGIN lab_s49_identity WITH PASSWORD = ' + QUOTENAME(@pw2, '''') + N', CHECK_POLICY = ON; '
  + N'ALTER LOGIN lab_s49_identity DISABLE; '
  + N'CREATE CREDENTIAL lab_s49_cred WITH IDENTITY = N''lab_s49_identity'', SECRET = ' + QUOTENAME(@secret, '''') + N';';
EXEC (@create);
CREATE ROLE lab_s49_role;
GO
EXEC msdb.dbo.sp_add_proxy @proxy_name = N'LabProxyCmd', @enabled = 1, @credential_name = N'lab_s49_cred';
EXEC msdb.dbo.sp_add_proxy @proxy_name = N'LabProxyNoGrant', @enabled = 1, @credential_name = N'lab_s49_cred';
EXEC msdb.dbo.sp_add_proxy @proxy_name = N'LabProxyOff', @enabled = 0, @credential_name = N'lab_s49_cred';
EXEC msdb.dbo.sp_add_proxy @proxy_name = N'LabProxySnap', @enabled = 1, @credential_name = N'lab_s49_cred';
GO
-- Subsystem grants: (proxy, subsystem id) 3 = CmdExec, 12 = PowerShell, 4 = Snapshot.
DECLARE @g TABLE (proxy sysname, subsystem_id int);
INSERT INTO @g VALUES (N'LabProxyCmd', 3), (N'LabProxyCmd', 12), (N'LabProxyNoGrant', 3),
  (N'LabProxyOff', 3), (N'LabProxySnap', 4);
DECLARE @proxy sysname, @sub int, @pid int;
DECLARE g CURSOR LOCAL FAST_FORWARD FOR SELECT proxy, subsystem_id FROM @g;
OPEN g;
FETCH NEXT FROM g INTO @proxy, @sub;
WHILE @@FETCH_STATUS = 0
BEGIN
  BEGIN TRY
    EXEC msdb.dbo.sp_grant_proxy_to_subsystem @proxy_name = @proxy, @subsystem_id = @sub;
  END TRY
  BEGIN CATCH
    PRINT 'seed-proxies: sp_grant_proxy_to_subsystem refused; planting the row directly (LAB ONLY)';
  END CATCH
  -- Whether the procedure raised, returned 1 or worked, make sure the row is there.
  SELECT @pid = proxy_id FROM msdb.dbo.sysproxies WHERE name = @proxy;
  IF NOT EXISTS (SELECT 1 FROM msdb.dbo.sysproxysubsystem WHERE proxy_id = @pid AND subsystem_id = @sub)
    INSERT INTO msdb.dbo.sysproxysubsystem (subsystem_id, proxy_id) VALUES (@sub, @pid);
  FETCH NEXT FROM g INTO @proxy, @sub;
END
CLOSE g;
DEALLOCATE g;
GO
EXEC msdb.dbo.sp_grant_login_to_proxy @login_name = N'lab_s49_user', @proxy_name = N'LabProxyCmd';
EXEC msdb.dbo.sp_grant_login_to_proxy @msdb_role = N'lab_s49_role', @proxy_name = N'LabProxyCmd';
EXEC msdb.dbo.sp_grant_login_to_proxy @fixed_server_role = N'sysadmin', @proxy_name = N'LabProxyCmd';
EXEC msdb.dbo.sp_grant_login_to_proxy @login_name = N'lab_s49_user', @proxy_name = N'LabProxyOff';
EXEC msdb.dbo.sp_grant_login_to_proxy @login_name = N'lab_s49_user', @proxy_name = N'LabProxySnap';
GO
-- Fail loudly if the fixture is not what lab/assert-proxies.py expects.
IF (SELECT COUNT(*) FROM msdb.dbo.sysproxies) <> 4
   OR EXISTS (SELECT 1 FROM msdb.dbo.sysproxies p LEFT JOIN sys.credentials c ON c.credential_id = p.credential_id
              WHERE c.name IS NULL OR c.name <> N'lab_s49_cred' OR c.credential_identity <> N'lab_s49_identity')
  THROW 50082, 'seed-proxies: expected exactly four proxies on lab_s49_cred (lab_s49_identity).', 1;
IF (SELECT enabled FROM msdb.dbo.sysproxies WHERE name = N'LabProxyOff') <> 0
   OR EXISTS (SELECT 1 FROM msdb.dbo.sysproxies WHERE name <> N'LabProxyOff' AND enabled <> 1)
  THROW 50083, 'seed-proxies: only LabProxyOff may be disabled.', 1;
IF (SELECT COUNT(*) FROM msdb.dbo.sysproxysubsystem ps JOIN msdb.dbo.sysproxies p ON p.proxy_id = ps.proxy_id
    WHERE (p.name = N'LabProxyCmd' AND ps.subsystem_id IN (3, 12))
       OR (p.name IN (N'LabProxyNoGrant', N'LabProxyOff') AND ps.subsystem_id = 3)
       OR (p.name = N'LabProxySnap' AND ps.subsystem_id = 4)) <> 5
   OR (SELECT COUNT(*) FROM msdb.dbo.sysproxysubsystem) <> 5
  THROW 50084, 'seed-proxies: subsystem rows are not exactly as planted.', 1;
IF (SELECT COUNT(*) FROM msdb.dbo.sysproxylogin pl JOIN msdb.dbo.sysproxies p ON p.proxy_id = pl.proxy_id
    WHERE p.name = N'LabProxyCmd') <> 3
   OR EXISTS (SELECT 1 FROM msdb.dbo.sysproxylogin pl JOIN msdb.dbo.sysproxies p ON p.proxy_id = pl.proxy_id
              WHERE p.name = N'LabProxyNoGrant')
   OR (SELECT COUNT(*) FROM msdb.dbo.sysproxylogin) <> 5
  THROW 50085, 'seed-proxies: proxy grantees are not exactly as planted.', 1;
-- Exact grantee set, compared in both directions: every planted (proxy, flags, sid) exists and
-- no other row does. Each negative control depends on its own row (sysadmin role flags 1,
-- lab_s49_user on the disabled and the Snapshot-only proxy).
DECLARE @want TABLE (proxy sysname, flags int, sid varbinary(85));
INSERT INTO @want VALUES
  (N'LabProxyCmd', 0, SUSER_SID(N'lab_s49_user')),
  (N'LabProxyCmd', 2, (SELECT sid FROM msdb.sys.database_principals WHERE name = N'lab_s49_role' AND type = 'R')),
  (N'LabProxyCmd', 1, SUSER_SID(N'sysadmin')),
  (N'LabProxyOff', 0, SUSER_SID(N'lab_s49_user')),
  (N'LabProxySnap', 0, SUSER_SID(N'lab_s49_user'));
IF EXISTS (SELECT 1 FROM @want WHERE sid IS NULL)
   OR EXISTS (SELECT w.proxy, w.flags, w.sid FROM @want w
              EXCEPT SELECT p.name, pl.flags, pl.sid FROM msdb.dbo.sysproxylogin pl
                     JOIN msdb.dbo.sysproxies p ON p.proxy_id = pl.proxy_id)
   OR EXISTS (SELECT p.name, pl.flags, pl.sid FROM msdb.dbo.sysproxylogin pl
                     JOIN msdb.dbo.sysproxies p ON p.proxy_id = pl.proxy_id
              EXCEPT SELECT w.proxy, w.flags, w.sid FROM @want w)
  THROW 50086, 'seed-proxies: proxy grantee rows (proxy, flags, sid) are not exactly as planted.', 1;
-- The exclusions S49 relies on: sa is a DIRECT sysadmin member, lab_s49_user is not a member of
-- any server role, and lab_s49_role is a role in msdb.
IF IS_SRVROLEMEMBER(N'sysadmin', N'sa') <> 1
   OR NOT EXISTS (SELECT 1 FROM sys.server_role_members rm
                  JOIN sys.server_principals r ON r.principal_id = rm.role_principal_id
                  JOIN sys.server_principals m ON m.principal_id = rm.member_principal_id
                  WHERE r.name = N'sysadmin' AND m.name = N'sa')
   OR EXISTS (SELECT 1 FROM sys.server_role_members rm
              JOIN sys.server_principals m ON m.principal_id = rm.member_principal_id
              WHERE m.name = N'lab_s49_user')
  THROW 50087, 'seed-proxies: sa is not a direct sysadmin member, or lab_s49_user holds a server role.', 1;
PRINT 'seed-proxies: LabProxyCmd granted to lab_s49_user and lab_s49_role; four controls planted';
GO
