-- LAB ONLY. Never run this on a real server.
-- Plants database owners for S33 (database owner check):
--   OwnerLogin     owned by lab_db_owner, an enabled SQL login other than sa
--                  -> S33 lists it: 'owned by an enabled login other than sa'.
--   OwnerGone      owned by lab_gone_owner, whose login is then dropped. DROP LOGIN on a
--                  database owner fails with Msg 15174 (proved here), so the database is
--                  detached, the login dropped, and the files attached again by sa. Sources
--                  disagree on whether attach keeps the old owner SID or makes the attaching
--                  login the owner; lab/run-lab.sh reads the real outcome as sa and passes it
--                  to lab/assert-owner.py, which then expects 'owner has no login' or no row.
--   OwnerDisabled  owned by lab_db_owner_off, a DISABLED SQL login -> not listed.
--   OwnerSnap      database snapshot of OwnerLogin, created by lab_db_owner, so its owner is
--                  that enabled non-sa login too -> not listed (snapshots are skipped).
--   OwnerSa        owned by sa (principal_id 1) -> not listed.
-- Logins get random throwaway passwords, generated here and never shown.
-- Run it as sa on a disposable container (lab/run-lab.sh does this).
SET NOCOUNT ON;
USE master;
GO
-- The detach / drop login / attach steps run once: refuse a re-run instead of half-seeding.
IF DB_ID('OwnerGone') IS NOT NULL OR DB_ID('OwnerSnap') IS NOT NULL
  THROW 50029, 'seed-owner: already seeded; run it once on a fresh lab container.', 1;
GO
IF SUSER_ID('lab_db_owner') IS NULL
BEGIN
  DECLARE @pw nvarchar(80) = CONVERT(nvarchar(36), NEWID()) + N'-' + CONVERT(nvarchar(36), NEWID());
  DECLARE @s nvarchar(400) = N'CREATE LOGIN lab_db_owner WITH PASSWORD = ' + QUOTENAME(@pw, '''') + N';';
  EXEC (@s);  -- not sp_executesql: it fails with Msg 17750 on BIN2 servers (2022 Linux)
END
IF SUSER_ID('lab_db_owner_off') IS NULL
BEGIN
  DECLARE @pw2 nvarchar(80) = CONVERT(nvarchar(36), NEWID()) + N'-' + CONVERT(nvarchar(36), NEWID());
  DECLARE @s2 nvarchar(400) = N'CREATE LOGIN lab_db_owner_off WITH PASSWORD = ' + QUOTENAME(@pw2, '''') + N';';
  EXEC (@s2);
END
IF SUSER_ID('lab_gone_owner') IS NULL AND DB_ID('OwnerGone') IS NULL
BEGIN
  DECLARE @pw3 nvarchar(80) = CONVERT(nvarchar(36), NEWID()) + N'-' + CONVERT(nvarchar(36), NEWID());
  DECLARE @s3 nvarchar(400) = N'CREATE LOGIN lab_gone_owner WITH PASSWORD = ' + QUOTENAME(@pw3, '''') + N';';
  EXEC (@s3);
END
GO
IF DB_ID('OwnerLogin') IS NULL CREATE DATABASE OwnerLogin;
IF DB_ID('OwnerDisabled') IS NULL CREATE DATABASE OwnerDisabled;
IF DB_ID('OwnerSa') IS NULL CREATE DATABASE OwnerSa;
IF DB_ID('OwnerGone') IS NULL
  CREATE DATABASE OwnerGone
    ON (NAME = OwnerGone, FILENAME = '/var/opt/mssql/data/OwnerGone.mdf')
    LOG ON (NAME = OwnerGone_log, FILENAME = '/var/opt/mssql/data/OwnerGone_log.ldf');
GO
ALTER DATABASE OwnerLogin SET RECOVERY SIMPLE;
ALTER DATABASE OwnerDisabled SET RECOVERY SIMPLE;
ALTER DATABASE OwnerSa SET RECOVERY SIMPLE;
ALTER DATABASE OwnerGone SET RECOVERY SIMPLE;
GO
ALTER AUTHORIZATION ON DATABASE::OwnerLogin TO lab_db_owner;
ALTER AUTHORIZATION ON DATABASE::OwnerDisabled TO lab_db_owner_off;
ALTER AUTHORIZATION ON DATABASE::OwnerGone TO lab_gone_owner;
ALTER LOGIN lab_db_owner_off DISABLE;
-- sa by SID 0x01, so a renamed sa still works.
DECLARE @sa sysname = SUSER_SNAME(0x01);
DECLARE @a nvarchar(300) = N'ALTER AUTHORIZATION ON DATABASE::OwnerSa TO ' + QUOTENAME(@sa) + N';';
EXEC (@a);
GO
-- Msg 15174 proof: the engine refuses to drop a login that owns a database.
DECLARE @refused int = 0;
BEGIN TRY
  DROP LOGIN lab_gone_owner;
END TRY
BEGIN CATCH
  IF ERROR_NUMBER() = 15174 SET @refused = 1;
END CATCH
IF @refused <> 1 OR SUSER_ID('lab_gone_owner') IS NULL
  THROW 50030, 'seed-owner: DROP LOGIN of a database owner was not refused with Msg 15174.', 1;
GO
-- The side door: detach, drop the (no longer owning) login, attach the same files as sa.
EXEC sp_detach_db @dbname = N'OwnerGone';
GO
DROP LOGIN lab_gone_owner;
GO
CREATE DATABASE OwnerGone
  ON (FILENAME = '/var/opt/mssql/data/OwnerGone.mdf'),
     (FILENAME = '/var/opt/mssql/data/OwnerGone_log.ldf')
  FOR ATTACH;
GO
-- The snapshot is created by lab_db_owner, so it is owned by an enabled non-sa login:
-- only the snapshot filter keeps it out of S33. The grant is revoked straight after.
GRANT CREATE ANY DATABASE TO lab_db_owner;
GO
EXECUTE AS LOGIN = 'lab_db_owner';
IF DB_ID('OwnerSnap') IS NULL
  CREATE DATABASE OwnerSnap ON (NAME = OwnerLogin, FILENAME = '/var/opt/mssql/data/OwnerSnap.ss')
    AS SNAPSHOT OF OwnerLogin;
REVERT;
GO
REVOKE CREATE ANY DATABASE FROM lab_db_owner;
GO
-- Fail loudly if the fixture is not what lab/assert-owner.py expects.
IF (SELECT owner_sid FROM sys.databases WHERE name = N'OwnerLogin') <> SUSER_SID('lab_db_owner')
  THROW 50031, 'seed-owner: OwnerLogin is not owned by lab_db_owner.', 1;
IF (SELECT owner_sid FROM sys.databases WHERE name = N'OwnerDisabled') <> SUSER_SID('lab_db_owner_off')
  OR (SELECT is_disabled FROM sys.server_principals WHERE name = N'lab_db_owner_off') <> 1
  THROW 50032, 'seed-owner: OwnerDisabled is not owned by the disabled login lab_db_owner_off.', 1;
IF (SELECT owner_sid FROM sys.databases WHERE name = N'OwnerSa') <> 0x01
  THROW 50033, 'seed-owner: OwnerSa is not owned by sa.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.databases WHERE name = N'OwnerSnap'
               AND source_database_id = DB_ID('OwnerLogin') AND owner_sid = SUSER_SID('lab_db_owner'))
  THROW 50034, 'seed-owner: OwnerSnap is not a snapshot of OwnerLogin owned by lab_db_owner.', 1;
IF EXISTS (SELECT 1 FROM sys.server_permissions p JOIN sys.server_principals sp ON sp.principal_id = p.grantee_principal_id
           WHERE sp.name = N'lab_db_owner' AND p.permission_name = N'CREATE ANY DATABASE')
  THROW 50035, 'seed-owner: CREATE ANY DATABASE was not revoked from lab_db_owner.', 1;
IF SUSER_ID('lab_gone_owner') IS NOT NULL OR DB_ID('OwnerGone') IS NULL
  OR (SELECT state FROM sys.databases WHERE name = N'OwnerGone') <> 0
  THROW 50036, 'seed-owner: OwnerGone is not attached ONLINE with its owner login dropped.', 1;
PRINT 'seed-owner: OwnerLogin (enabled non-sa owner), OwnerGone (owner login dropped) planted; '
    + 'OwnerDisabled, OwnerSnap, OwnerSa controls; Msg 15174 proven';
GO
