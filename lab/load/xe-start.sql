-- LAB ONLY. Run as sa on the throwaway container.
-- One event per batch the hc_reader login completes: server duration, CPU,
-- logical/physical reads, writes and rows. Query Store is not used because it
-- cannot be enabled on master, and the instance checks run in master.
SET NOCOUNT ON;
IF EXISTS (SELECT 1 FROM sys.server_event_sessions WHERE name = N'hc_load')
  DROP EVENT SESSION hc_load ON SERVER;
GO
CREATE EVENT SESSION hc_load ON SERVER
ADD EVENT sqlserver.sql_batch_completed (
  ACTION (sqlserver.session_id, sqlserver.database_name, sqlserver.server_principal_name)
  WHERE sqlserver.server_principal_name = N'hc_reader')
ADD TARGET package0.event_file (SET filename = N'/var/opt/mssql/log/hc_load.xel', max_file_size = 50)
WITH (MAX_DISPATCH_LATENCY = 1 SECONDS, EVENT_RETENTION_MODE = NO_EVENT_LOSS);
GO
ALTER EVENT SESSION hc_load ON SERVER STATE = START;
GO
