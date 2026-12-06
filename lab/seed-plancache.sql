-- LAB ONLY. Never run this on a real server.
-- Plants the S54 (single-use plan cache) fixture on a throwaway container: 5,000 distinct
-- single-use ad hoc batches, each a read-only 'SELECT COUNT(*) AS lab_s54_<n> FROM sys.objects;'.
-- The batches differ only in the column alias and carry no literal, so simple parameterization
-- cannot fold them into one plan and each one is a separate Adhoc compiled plan with usecounts
-- 1 (reading a table keeps the plan from being a zero-cost plan that might not be cached). The
-- 'optimize for ad hoc workloads' option stays at its default 0 (checked below; never changed).
-- The planted single-use ad hoc plans stay far below S54's 512 MB threshold, so lab/assert-plancache.py does not
-- expect an S54 row: it runs S54's own SQL with the thresholds at 0, as sa and as the reader,
-- checks the planted plans are counted, and checks the reader's real S54 result is what sa's
-- numbers predict. Nothing here clears the plan cache or changes a server option.
-- Why 5,000: each planted plan takes about 57 KB, so 5,000 plans are about 290 MB. Every lab
-- seed and check adds other plans (about 350 MB by S64), and 2,000 plans (about 115 MB) fell
-- to 24.8% of the cache, inside the assert's inconclusive band around S54's 25% threshold.
-- 5,000 keeps the share well above 25% and the planted MB well below the 512 MB floor
-- (tests/test_lab_plancache.py checks both margins).
-- Run it as sa on a disposable container (lab/run-lab.sh does this).
SET NOCOUNT ON;
USE master;
GO
IF NOT EXISTS (SELECT 1 FROM sys.configurations WHERE name = 'optimize for ad hoc workloads'
               AND CAST(value_in_use AS int) = 0 AND CAST(value AS int) = 0)
  THROW 50150, 'seed-plancache: optimize for ad hoc workloads is not 0 in use and configured.', 1;
GO
DECLARE @i int = 1, @sql nvarchar(200);
WHILE @i <= 5000
BEGIN
  SET @sql = N'SELECT COUNT(*) AS lab_s54_' + CAST(@i AS nvarchar(11)) + N' FROM sys.objects;';
  EXEC (@sql);
  SET @i += 1;
END;
GO
-- Fail loudly if the planted single-use ad hoc plans are not in the cache.
DECLARE @n int = (SELECT COUNT(*) FROM sys.dm_exec_cached_plans cp
                  CROSS APPLY sys.dm_exec_sql_text(cp.plan_handle) st
                  WHERE cp.usecounts = 1 AND cp.objtype = 'Adhoc' AND cp.cacheobjtype = 'Compiled Plan'
                    AND st.text LIKE N'SELECT COUNT(*) AS lab[_]s54[_]% FROM sys.objects;');
IF @n < 5000
  THROW 50151, 'seed-plancache: fewer than 5000 planted single-use ad hoc plans are cached.', 1;
PRINT 'seed-plancache: 5000 single-use ad hoc batches cached; optimize for ad hoc workloads 0';
GO
