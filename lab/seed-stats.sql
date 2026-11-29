-- LAB ONLY. Never run this on a real server.
-- D12 (statistics) fixture. Run as sa after seed-demo.sql.
-- defect: StatsOff has AUTO_UPDATE_STATISTICS OFF and a table with an index (so it has
-- statistics), so D12 must list its 'AUTO_UPDATE_STATISTICS OFF' row.
-- control: DemoShop gets AUTO_UPDATE_STATISTICS explicitly ON, so D12 must NOT list an
-- OFF row for it. A 'stale' row needs statistics last updated more than 7 days ago, which a
-- fresh container cannot hold, so the stale branch is proven offline only.
SET NOCOUNT ON;
IF DB_ID('StatsOff') IS NULL CREATE DATABASE StatsOff;
GO
ALTER DATABASE StatsOff SET AUTO_UPDATE_STATISTICS OFF;
ALTER DATABASE DemoShop SET AUTO_UPDATE_STATISTICS ON;
GO
USE StatsOff;
IF OBJECT_ID('dbo.Readings') IS NULL
  CREATE TABLE dbo.Readings (ReadingID int IDENTITY PRIMARY KEY, Val int NOT NULL);
GO
INSERT dbo.Readings (Val) SELECT TOP (2000) ABS(CHECKSUM(NEWID())) % 1000 FROM sys.all_objects a CROSS JOIN sys.all_objects b;
UPDATE STATISTICS dbo.Readings;
GO
