-- LAB ONLY. Run as sa with: sqlcmd -h -1 -W -s <0x1F> -x
-- One row per captured batch. Batch text is not printed (it has line breaks);
-- its hash is, normalised the same way as measure_collector.norm():
-- CR removed, LF and TAB -> space, leading/trailing spaces trimmed, UTF-16 SHA-256.
-- Units: duration and cpu_time are microseconds.
SET NOCOUNT ON;
SET QUOTED_IDENTIFIER ON;  -- XML .value() needs it; sqlcmd defaults it OFF (Msg 1934)
WITH x AS (
  SELECT CAST(event_data AS xml) AS e
  FROM sys.fn_xe_file_target_read_file(N'/var/opt/mssql/log/hc_load*.xel', NULL, NULL, NULL)
)
SELECT
  'XE',
  e.value('(event/@timestamp)[1]', 'varchar(40)'),
  e.value('(event/action[@name="session_id"]/value)[1]', 'int'),
  e.value('(event/action[@name="database_name"]/value)[1]', 'nvarchar(128)'),
  e.value('(event/data[@name="duration"]/value)[1]', 'bigint'),
  e.value('(event/data[@name="cpu_time"]/value)[1]', 'bigint'),
  e.value('(event/data[@name="logical_reads"]/value)[1]', 'bigint'),
  e.value('(event/data[@name="physical_reads"]/value)[1]', 'bigint'),
  e.value('(event/data[@name="writes"]/value)[1]', 'bigint'),
  e.value('(event/data[@name="row_count"]/value)[1]', 'bigint'),
  e.value('(event/data[@name="result"]/text)[1]', 'varchar(20)'),
  CONVERT(varchar(64), HASHBYTES('SHA2_256',
    LTRIM(RTRIM(REPLACE(REPLACE(REPLACE(
      e.value('(event/data[@name="batch_text"]/value)[1]', 'nvarchar(max)'),
      NCHAR(13), N''), NCHAR(10), N' '), NCHAR(9), N' ')))), 2),
  -- per-run token (sqlcmd -H from measure_collector.py): client-supplied correlation that
  -- separates runs of isolated, trusted lab clients; not proof of who sent the batch.
  -- Printed as hex of the UTF-16LE bytes (no 0x), so no space, line break or separator in a
  -- hostname can be trimmed or split by sqlcmd; aggregate.py decodes it exactly.
  CONVERT(varchar(512), CAST(
    e.value('(event/action[@name="client_hostname"]/value)[1]', 'nvarchar(128)') AS varbinary(256)), 2)
FROM x
ORDER BY 2;
-- One trailer row: how many .xel files and events were read. More than one file means
-- rollover (events may be lost) or a stale file from an earlier capture.
SELECT 'XEF', COUNT(DISTINCT file_name), COUNT(*)
FROM sys.fn_xe_file_target_read_file(N'/var/opt/mssql/log/hc_load*.xel', NULL, NULL, NULL);
GO
