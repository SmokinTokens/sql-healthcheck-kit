-- LAB ONLY. Never run this on a real server.
-- Plants the S68 (default language, two digit year cutoff) fixture on a throwaway container:
--   'default language' = 23 (British English: dateformat dmy, datefirst 1; dynamic) -> S68 lists
--     one 'default language' row, 23 in use and configured;
--   'two digit year cutoff' = 2030 (advanced, dynamic) -> S68 lists one 'two digit year cutoff'
--     row, 2030 in use and configured (two-digit years read as 1931 to 2030).
-- Why British English and not another language: the default language applies to logins created
-- afterwards, and the lab driver creates the reader login hc_reader later without DEFAULT_LANGUAGE, so
-- hc_reader gets this language. British English keeps English system messages (message group
-- 1033), which sqlhc/runner.py matches (for example 'Cannot open database'), while its dmy date
-- format still exercises the kit under a non-us_english date order. A language with other
-- message text (French, German) would change those messages for the reader. sa keeps us_english.
-- The pending and not-judged branches are proven offline only.
-- 'two digit year cutoff' is an advanced option. This seed changes no other option: it needs
-- 'show advanced options' already 1 in use and configured (earlier lab seeds such as
-- seed-workers.sql turn it on) and fails loudly otherwise.
-- RECONFIGURE clears the plan cache, so lab/run-lab.sh runs this BEFORE seed-plancache.sql.
-- lab/run-lab.sh then reads both options and the languages as sa, and lab/assert-datelang.py
-- predicts every column of the reader's S68 rows from that read.
-- Run it as sa on a disposable container (lab/run-lab.sh does this).
SET NOCOUNT ON;
USE master;
GO
-- Fresh-container guard: both options at their defaults (0 and 2049).
IF NOT EXISTS (SELECT 1 FROM sys.configurations WHERE name = 'default language'
               AND CAST(value AS int) = 0 AND CAST(value_in_use AS int) = 0)
  THROW 50240, 'seed-datelang: default language is not the default 0 before seeding; run it once on a fresh lab container.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.configurations WHERE name = 'two digit year cutoff'
               AND CAST(value AS int) = 2049 AND CAST(value_in_use AS int) = 2049)
  THROW 50241, 'seed-datelang: two digit year cutoff is not the default 2049 before seeding; run it once on a fresh lab container.', 1;
-- Both values must be 1: a configured 0 still waiting would be applied by this seed's RECONFIGURE,
-- which would turn advanced options off as a side effect.
IF NOT EXISTS (SELECT 1 FROM sys.configurations
               WHERE name = 'show advanced options' AND CAST(value_in_use AS int) = 1
                 AND CAST(value AS int) = 1)
  THROW 50242, 'seed-datelang: show advanced options is not 1 in use and configured; run the earlier lab seeds first.', 1;
-- langid 23 must be British English with English messages, dmy and Monday first.
IF NOT EXISTS (SELECT 1 FROM sys.syslanguages WHERE langid = 23 AND alias = N'British English'
               AND dateformat = N'dmy' AND datefirst = 1 AND msglangid = 1033)
  THROW 50243, 'seed-datelang: langid 23 is not British English (dmy, datefirst 1, English messages).', 1;
GO
EXEC sp_configure 'default language', 23;
EXEC sp_configure 'two digit year cutoff', 2030;
RECONFIGURE;
GO
-- Fail loudly if the fixture is not what lab/assert-datelang.py expects: both options in use and
-- configured at the planted values and dynamic.
IF NOT EXISTS (SELECT 1 FROM sys.configurations WHERE name = 'default language'
               AND CAST(value_in_use AS int) = 23 AND CAST(value AS int) = 23
               AND CAST(is_dynamic AS int) = 1)
  THROW 50244, 'seed-datelang: default language is not 23 in use and configured, or not dynamic.', 1;
IF NOT EXISTS (SELECT 1 FROM sys.configurations WHERE name = 'two digit year cutoff'
               AND CAST(value_in_use AS int) = 2030 AND CAST(value AS int) = 2030
               AND CAST(is_dynamic AS int) = 1)
  THROW 50245, 'seed-datelang: two digit year cutoff is not 2030 in use and configured, or not dynamic.', 1;
PRINT 'seed-datelang: default language 23 (British English) and two digit year cutoff 2030 in use and configured';
GO
