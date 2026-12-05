-- LAB ONLY. Never run this on a real server.
-- Plants SQL Agent operators and alerts in msdb for S32 (severe-error alert coverage):
--   lab_s32_on         enabled operator
--   lab_s32_off        disabled operator
--   lab_s32_sev19      severity 19, enabled, unfiltered, notifies lab_s32_on    -> covered
--   lab_s32_sev20_off  severity 20, DISABLED                                    -> 'no enabled alert'
--   lab_s32_err823_db  error 823, enabled, filtered to database DemoShop        -> 'only ... filtered'
--   lab_s32_err824     error 824, enabled, unfiltered, notifies lab_s32_off by e-mail and
--                      lab_s32_on with notification_method 0 (every method off)
--                                                                               -> 'notifies no enabled operator'
--   lab_s32_err825     error 825, enabled, unfiltered, notifies lab_s32_on      -> covered
--   lab_s32_err825_kw  error 825, enabled, keyword-filtered (second 825 alert, count 2)
-- Severity 21-25 get no alert. Enabled alert counts S32 must report: severity 19 = 1, 20-25 = 0,
-- error 823 = 1, 824 = 1, 825 = 2. The lab container runs SQL Server on Linux, where Agent
-- alerts are not supported, so S32 lists all ten conditions with that reason and only the
-- counts prove the reader's msdb reads (S32 reads sysnotifications.notification_method too,
-- so a missing column grant makes it error); the Windows issue labels and coverage logic,
-- including the zero-method row, are tested offline.
-- The operator addresses use the reserved .invalid domain; S32 never reads them.
-- Run it as sa on a disposable container after seed-demo.sql (lab/run-lab.sh does this).
SET NOCOUNT ON;
USE msdb;
GO
IF EXISTS (SELECT 1 FROM msdb.dbo.sysalerts WHERE name LIKE N'lab[_]s32[_]%')
  THROW 50040, 'seed-alerts: lab_s32 alerts already exist; use a fresh container.', 1;
IF EXISTS (SELECT 1 FROM msdb.dbo.sysoperators WHERE name LIKE N'lab[_]s32[_]%')
  THROW 50041, 'seed-alerts: lab_s32 operators already exist; use a fresh container.', 1;
IF DB_ID(N'DemoShop') IS NULL
  THROW 50042, 'seed-alerts: DemoShop is missing; run seed-demo.sql first.', 1;
GO
EXEC msdb.dbo.sp_add_operator @name = N'lab_s32_on', @enabled = 1, @email_address = N'lab-on@example.invalid';
EXEC msdb.dbo.sp_add_operator @name = N'lab_s32_off', @enabled = 0, @email_address = N'lab-off@example.invalid';
GO
EXEC msdb.dbo.sp_add_alert @name = N'lab_s32_sev19', @severity = 19, @enabled = 1;
EXEC msdb.dbo.sp_add_notification @alert_name = N'lab_s32_sev19', @operator_name = N'lab_s32_on', @notification_method = 1;
EXEC msdb.dbo.sp_add_alert @name = N'lab_s32_sev20_off', @severity = 20, @enabled = 0;
EXEC msdb.dbo.sp_add_alert @name = N'lab_s32_err823_db', @message_id = 823, @severity = 0, @enabled = 1,
  @database_name = N'DemoShop';
EXEC msdb.dbo.sp_add_alert @name = N'lab_s32_err824', @message_id = 824, @severity = 0, @enabled = 1;
EXEC msdb.dbo.sp_add_notification @alert_name = N'lab_s32_err824', @operator_name = N'lab_s32_off', @notification_method = 1;
EXEC msdb.dbo.sp_add_notification @alert_name = N'lab_s32_err824', @operator_name = N'lab_s32_on', @notification_method = 1;
EXEC msdb.dbo.sp_add_alert @name = N'lab_s32_err825', @message_id = 825, @severity = 0, @enabled = 1;
EXEC msdb.dbo.sp_add_notification @alert_name = N'lab_s32_err825', @operator_name = N'lab_s32_on', @notification_method = 1;
EXEC msdb.dbo.sp_add_alert @name = N'lab_s32_err825_kw', @message_id = 825, @severity = 0, @enabled = 1,
  @event_description_keyword = N'lab';
GO
-- Zero-method association: set lab_s32_err824 -> lab_s32_on to notification_method 0 directly
-- as sa. Lab only: never edit msdb tables by hand on a real server.
-- msdb's own trigger trig_notification_ins_or_upd (FOR INSERT, UPDATE on sysnotifications,
-- created by instmsdb.sql) first runs DELETE ... WHERE notification_method = 0, so a plain
-- UPDATE or INSERT of a zero-method row is removed at once (that is why an earlier version of
-- this seed failed THROW 50045 with 3 rows). Disable that trigger for this one UPDATE only and
-- re-enable it in the same batch; THROW 50048 below fails the seed if it stays disabled.
-- sysalerts.has_notification keeps the e-mail bit the trigger set earlier; S32 does not read it.
DISABLE TRIGGER dbo.trig_notification_ins_or_upd ON msdb.dbo.sysnotifications;
UPDATE n SET n.notification_method = 0
FROM msdb.dbo.sysnotifications n
JOIN msdb.dbo.sysalerts a ON a.id = n.alert_id
JOIN msdb.dbo.sysoperators o ON o.id = n.operator_id
WHERE a.name = N'lab_s32_err824' AND o.name = N'lab_s32_on';
ENABLE TRIGGER dbo.trig_notification_ins_or_upd ON msdb.dbo.sysnotifications;
GO
IF NOT EXISTS (SELECT 1 FROM msdb.sys.triggers WHERE name = N'trig_notification_ins_or_upd'
               AND parent_id = OBJECT_ID(N'msdb.dbo.sysnotifications') AND is_disabled = 0)
  THROW 50048, 'seed-alerts: msdb trigger trig_notification_ins_or_upd is not enabled again.', 1;
GO
-- Fail loudly if the fixture is not what lab/assert-alerts.py expects.
IF (SELECT COUNT(*) FROM msdb.dbo.sysalerts WHERE name LIKE N'lab[_]s32[_]%') <> 6
  THROW 50043, 'seed-alerts: expected 6 lab_s32 alerts.', 1;
IF (SELECT COUNT(*) FROM msdb.dbo.sysoperators WHERE name = N'lab_s32_off' AND enabled = 0) <> 1
  THROW 50044, 'seed-alerts: lab_s32_off is not a disabled operator.', 1;
IF (SELECT COUNT(*) FROM msdb.dbo.sysnotifications n JOIN msdb.dbo.sysalerts a ON a.id = n.alert_id
    WHERE a.name LIKE N'lab[_]s32[_]%') <> 4
  THROW 50045, 'seed-alerts: expected 4 lab_s32 notifications.', 1;
IF EXISTS (SELECT 1 FROM msdb.dbo.sysalerts WHERE name NOT LIKE N'lab[_]s32[_]%'
           AND (severity BETWEEN 19 AND 25 OR message_id IN (823, 824, 825)))
  THROW 50046, 'seed-alerts: msdb holds other alerts on the S32 conditions; use a fresh container.', 1;
IF (SELECT COUNT(*) FROM msdb.dbo.sysnotifications n JOIN msdb.dbo.sysalerts a ON a.id = n.alert_id
    WHERE a.name LIKE N'lab[_]s32[_]%' AND n.notification_method = 0) <> 1
   OR NOT EXISTS (SELECT 1 FROM msdb.dbo.sysnotifications n
    JOIN msdb.dbo.sysalerts a ON a.id = n.alert_id
    JOIN msdb.dbo.sysoperators o ON o.id = n.operator_id
    WHERE a.name = N'lab_s32_err824' AND o.name = N'lab_s32_on' AND o.enabled = 1
      AND n.notification_method = 0)
  THROW 50047, 'seed-alerts: expected one zero-method notification (lab_s32_err824 to lab_s32_on).', 1;
PRINT 'seed-alerts: lab_s32 operators (on, off), 6 alerts and one zero-method notification planted';
GO
