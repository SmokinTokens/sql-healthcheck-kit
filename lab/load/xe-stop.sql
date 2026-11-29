-- LAB ONLY. Run as sa. Stops the capture; the .xel file stays for xe-export.sql.
SET NOCOUNT ON;
IF EXISTS (SELECT 1 FROM sys.dm_xe_sessions WHERE name = N'hc_load')
  ALTER EVENT SESSION hc_load ON SERVER STATE = STOP;
GO
