-- LAB ONLY. Never run this on a real server.
-- Plants one extra server permission on the public server role for S42:
--   GRANT VIEW SERVER STATE TO public  -> S42 lists exactly this row
-- The defaults (GRANT VIEW ANY DATABASE, GRANT CONNECT on the default TSQL endpoints 2-5)
-- stay in place and are the negative control: S42 must not list them.
-- hc_reader already holds VIEW SERVER STATE (sql/grant-reader.sql), so this grant does not
-- widen what the reader can do, and it is not one of the rights the reader's guard refuses.
-- Run it as sa on a disposable container (lab/run-lab.sh does this).
SET NOCOUNT ON;
USE master;
GO
IF EXISTS (SELECT 1 FROM sys.server_permissions p
           JOIN sys.server_principals r ON r.principal_id = p.grantee_principal_id AND r.name = N'public'
           WHERE p.class = 100 AND p.permission_name = N'VIEW SERVER STATE')
  THROW 50060, 'seed-public: public already has VIEW SERVER STATE; run it once on a fresh lab container.', 1;
GO
GRANT VIEW SERVER STATE TO public;
GO
-- Fail loudly if the fixture is not what lab/assert-public.py expects: exactly one GRANT or
-- GRANT_WITH_GRANT_OPTION row on public beyond the defaults, and it is the planted one.
IF NOT EXISTS (SELECT 1 FROM sys.server_permissions p
               JOIN sys.server_principals r ON r.principal_id = p.grantee_principal_id AND r.name = N'public'
               WHERE p.class = 100 AND p.permission_name = N'VIEW SERVER STATE' AND p.state = 'G')
  THROW 50061, 'seed-public: GRANT VIEW SERVER STATE TO public is not in sys.server_permissions.', 1;
IF (SELECT COUNT(*) FROM sys.server_permissions p
    JOIN sys.server_principals r ON r.principal_id = p.grantee_principal_id AND r.name = N'public'
    WHERE p.state IN ('G', 'W')
      AND NOT (p.state = 'G' AND p.class = 100 AND p.permission_name = N'VIEW ANY DATABASE')
      AND NOT (p.state = 'G' AND p.class = 105 AND p.permission_name = N'CONNECT' AND p.major_id IN (2, 3, 4, 5))) <> 1
  THROW 50062, 'seed-public: public holds another server permission beyond the defaults.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.server_permissions p
               JOIN sys.server_principals r ON r.principal_id = p.grantee_principal_id AND r.name = N'public'
               WHERE p.state = 'G' AND p.class = 100 AND p.permission_name = N'VIEW ANY DATABASE')
  THROW 50063, 'seed-public: the default GRANT VIEW ANY DATABASE to public is missing (no negative control).', 1;
PRINT 'seed-public: GRANT VIEW SERVER STATE TO public planted; defaults kept as the control';
GO
