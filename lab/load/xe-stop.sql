-- LAB ONLY. Run as sa. Stops the capture; the .xel file stays for xe-export.sql.
-- Safe to run more than once and when the session never started: the driver runs
-- it on every exit path (success, failure, interrupt) so no capture keeps writing.
SET NOCOUNT ON;
IF EXISTS (SELECT 1 FROM sys.dm_xe_sessions WHERE name = N'hc_load')
  ALTER EVENT SESSION hc_load ON SERVER STATE = STOP;
GO
