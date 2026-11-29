-- LAB ONLY. Run as sa on the throwaway container.
-- One event per batch the hc_reader login completes: server duration, CPU,
-- logical/physical reads, writes and rows. Query Store is not used because it
-- cannot be enabled on master, and the instance checks run in master.
-- Storage is bounded: at most 2 files of 50 MB (100 MB total). One capture needs
-- one file; xe-export.sql reports the file count and aggregate.py --strict treats
-- any other count (rollover, so events may be gone, or a stale file) as incomplete.
-- Any driver that runs this must also run xe-stop.sql on every exit path, failures
-- included (for example from a shell EXIT trap). No driver ships in lab/load yet.
-- client_hostname carries the per-run token measure_collector.py sends with sqlcmd -H,
-- so aggregate.py can join each event to its run. That is client-supplied correlation for
-- isolated, trusted lab clients only, not proof of who sent the event.
SET NOCOUNT ON;
IF EXISTS (SELECT 1 FROM sys.server_event_sessions WHERE name = N'hc_load')
  DROP EVENT SESSION hc_load ON SERVER;
GO
CREATE EVENT SESSION hc_load ON SERVER
ADD EVENT sqlserver.sql_batch_completed (
  ACTION (sqlserver.session_id, sqlserver.database_name, sqlserver.server_principal_name,
          sqlserver.client_hostname)
  WHERE sqlserver.server_principal_name = N'hc_reader')
ADD TARGET package0.event_file (SET filename = N'/var/opt/mssql/log/hc_load.xel', max_file_size = 50,
  max_rollover_files = 2)
WITH (MAX_DISPATCH_LATENCY = 1 SECONDS, EVENT_RETENTION_MODE = NO_EVENT_LOSS);
GO
ALTER EVENT SESSION hc_load ON SERVER STATE = START;
GO
