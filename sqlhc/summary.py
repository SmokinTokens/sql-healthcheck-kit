"""Plain-English executive summary: category-prioritized findings, not measured risk.

Ranking is by area first, then severity, then check id:
Recoverability > Security > Configuration > Performance > Schema > Inventory.
Losing data you cannot get back outranks a breach risk, which outranks a
misconfiguration, which outranks a slow query. Inside one area, the check's own
severity breaks the tie. The texts are fixed strings written for a manager,
never built from server values, so nothing from the server reaches them.

Every check id in SERVER_CHECKS and DB_CHECKS must have an IMPACT entry
(tests/test_sqlhc.py enforces this). Info checks never become findings, but
they get a text too, so a later severity change cannot leave a gap.
"""

AREA_RANK = {
    "Recoverability": 0,
    "Integrity": 0,
    "Security": 1,
    "Configuration": 2,
    "Performance": 3,
    "Schema": 4,
    "Inventory": 5,
}

SEV_RANK = {"high": 0, "medium": 1, "low": 2, "info": 3}

IMPACT = {
    "S01": "This is the server's basic inventory and shows no risk by itself.",
    "S02": "For the listed databases, this server's backup history shows no full backup in the last 7 days, so a disk failure or mistake could lose data unless backups are kept another way; confirm coverage with a test restore.",
    "S03": "For the listed databases, this server's backup history shows no log backup in the last 24 hours, so a failure could lose recent work and the log file may keep growing; confirm actual backup coverage.",
    "S26": "These databases' latest full lacks checksums or is damaged, has only copy-only fulls, or cannot be matched to the current copy, so a restore may hide damage or fall short; check the plan with its owner first.",
    "S27": "History shows no native encryption on these databases' latest full; unless protected another way, anyone with a copy could read it, so verify how they are protected before changing anything.",
    "S29": "These certificates have no recorded private-key export or are expired/expiring for backup encryption; verify safe key copies and backup jobs, since expiry blocks new encrypted backups but not restores.",
    "S04": "These settings can let disk corruption go unnoticed, slow the server down without warning, or let database code gain more rights than intended.",
    "S05": "The databases run on an older query engine level, so they may miss newer query improvements, and a delayed upgrade can carry more risk of slow queries.",
    "S06": "Files set to grow by a percentage can take larger and larger growth steps as they get bigger, which may pause the application while each step is allocated.",
    "S07": "Default instance settings can let SQL Server starve the operating system of memory or waste CPU, which may show up as slowdowns at busy times.",
    "S08": "Each enabled sysadmin login can read, change or delete any data on the server, so one stolen password or mistake on any of them can affect the whole business.",
    "S09": "Logins with the password policy off can keep weak or never-changed passwords, which may make them easier targets for guessing attacks.",
    "S33": "These databases are owned by an enabled login other than sa, or by an account with no login here; the owner has full control of the database, so confirm each owner is intended before changing anything.",
    "S10": "The built-in administrator login (sa, even if renamed) is enabled, and it has full control, so a guessed or leaked password would hand over the whole server.",
    "S11": "Too few tempdb files can cause queueing inside SQL Server when many users sort or report at the same time.",
    "S12": "This shows where the server spends its waiting time, for context only.",
    "S13": "SQL Server estimates that some queries may run faster with an extra index, which may mean slower screens and reports for users; test before adding any.",
    "S14": "This lists the queries that use the most CPU, for context only.",
    "S22": "A recorded suspect_pages entry flags possible page damage, but is not proof of a read-error event or current corruption; have a DBA run DBCC CHECKDB, check SQL Server and storage logs, and confirm good backups.",
    "S23": "DBCC CHECKDB is overdue or unverifiable: the last success is older than 7 days, absent, or unreadable; damage could go unnoticed, so verify UNKNOWN dates with a DBA and schedule regular integrity checks.",
    "S21": "These files have averaged slow disk reads or writes since startup, which may make the application feel slow when it must go to disk; measure again under normal load.",
    "S24": "These SQL Agent jobs recorded a failed run in the last 7 days; if any of them does backups, integrity checks or data loads, that work may not have happened, so read each job's history to see what failed.",
    "S25": "These enabled SQL Agent jobs have no enabled schedule, so they run only when something else starts them; if any is meant to run on a timetable, it may have silently stopped.",
    "S31": "A disk holding database files had under 15% free space when checked; if it fills, the databases on it can stop accepting changes, so find what uses the space with its owner before deleting or shrinking anything.",
    "S32": "Recommended SQL Agent alerts for severe errors (fatal errors, disk read or corruption errors) are missing or name no enabled operator, so confirm with the owner how such errors reach a person.",
    "S34": "These settings allow, now or after RECONFIGURE, OS commands, OLE objects, ad hoc provider access, CLR without strict security or remote admin connections; confirm with their owners before changing anything.",
    "S35": "This SQL Server version is past Microsoft's mainstream or extended support date, so it gets fewer or no Microsoft fixes unless covered by Extended Security Updates; plan and test an upgrade with the application owner.",
    "S36": "SQL Server may write zeros before it can use new data-file space, so file growth, new databases and restores may take longer; enabling it is a security trade-off for the owner to decide.",
    "S37": "One parallel query may use more schedulers than Microsoft suggests for this CPU and NUMA layout, which may slow other work at busy times; any change needs testing with the workload owner.",
    "S38": "tempdb data files differ in size or growth, or use percent growth or no autogrow, so SQL Server may use some files more than others and lose part of the benefit of having several files.",
    "S39": "Locked pages are in use with max server memory at its default or unreadable, so SQL Server may leave too little memory for Windows and other processes, or the memory model could not be read.",
    "S40": "Cost threshold for parallelism is at the default 5 (in use or waiting for RECONFIGURE), so small queries may get parallel plans and use more CPU than needed, or the setting could not be read.",
    "S41": "These databases are not ONLINE or not open to all users, so applications may not reach them; some states are normal (a restore or standby copy), and an unknown row means the state could not be read.",
    "S42": "These server permissions are granted to the public role, which every login (new ones too) is a member of, so they reach any login without a DENY.",
    "S43": "These linked servers map every login without its own mapping to one fixed remote login, so such logins may share that remote identity if the link connects and allows queries or remote calls.",
    "S44": "These logon triggers run code at every login, so a fault in one can slow or block logins, sysadmin ones too; the check does not read their code.",
    "S45": "These server-level DDL triggers run code when the listed server or database changes happen; this is context and shows no risk by itself.",
    "S46": "Audit metadata shows no started audit, no unfiltered failed-login capture specification, or an enabled audit not STARTED; this is not proof of event delivery or compliance.",
    "S47": "SQL Server Agent is not reported Running or is not set to start automatically, so scheduled jobs such as backups and alerts may not run now or after a restart.",
    "S48": "These large files have small fixed autogrowth steps, which can cause repeated growth pauses and, for logs, additional virtual log files if substantial extra space is needed.",
    "S49": "msdb records enabled OS-step proxy grants not excluded as sysadmin-role or direct-member grants; effective privileges and job-step execution capability are not established.",
    "S50": "Contained database authentication is or will be on, or these databases are contained, so their users with passwords can connect without a server login now or once the option is on.",
    "S51": "The default trace setting is off or has a change waiting for RECONFIGURE, so its record of configuration changes, object changes and file growth may be absent now or later; confirm what records these instead.",
    "S52": "Cross-database ownership chaining is or will be on here, so permission checks can be skipped across databases and Microsoft warns a privileged database user may escalate toward sysadmin.",
    "S53": "These procedures in master are marked to run at service start with sysadmin permissions, now or once scan for startup procs is on; the check does not read their code.",
    "S54": "Single-use ad hoc plans hold at least 512 MB and a quarter of the plan cache with optimize for ad hoc workloads off, which can waste memory; whether the option helps depends on the workload.",
    "S55": "The backup checksum default is off or has a change waiting for RECONFIGURE, so backups that do not say CHECKSUM may skip page verification and carry a damaged page unnoticed.",
    "S56": "These engine options are set away from the default 0 or have a change waiting, and Microsoft advises against or rarely needs them, so they can risk stability or limit CPU and worker use.",
    "S57": "These optional features are on or configured on, which may be intended, and each adds a way to run code, send mail or reach other servers; check who uses each before any change.",
    "S58": "The server default fill factor is or will be below 100, so new indexes created without their own fill factor may leave free space on each page and need more reads and memory.",
    "S59": "These user databases may let commits return before they are on disk, so recent work can be lost on a crash, restart or failover, or still use legacy automatic checkpoints; check each with its owner.",
    "S60": "Parameterization and row versioning settings in these user databases can change query plans or grow the version store in tempdb or the database; they may be deliberate, so check each with its owner.",
    "S61": "These user databases are marked for change data capture or replication, often deliberately; confirm each feature with its owner and monitor the relevant capture, replication and cleanup processes.",
    "S62": "The async statistics setting can let queries compile with out-of-date statistics; it has no effect while AUTO_UPDATE_STATISTICS is OFF and may be deliberate, so review each database with its owner.",
    "S63": "Turning off automatic statistics creation can give poor query plans, and recursive triggers can let a trigger fire itself; both differ from the defaults and may be deliberate, so check each with its owner.",
    "S64": "These server tuning settings can cap user connections, refuse costly queries or change query memory and packet sizes; they are often set on purpose, so check each with its owner.",
    "S65": "Blocked process reporting can aid monitoring but is best effort; thresholds under 5 seconds may generate many reports, so confirm the setting and what collects the reports with the owner.",
    "S66": "A min server memory near max server memory can limit how much memory SQL Server gives back, and a changed cursor threshold alters API cursor keyset builds; both are often set on purpose, so check each with its owner.",
    "S67": "Changed default SET options may change results for clients that do not set their own; a remote query timeout of 0 removes the outgoing time-out unless a linked server sets one; check both with the owner.",
    "S68": "A changed default language or two digit year cutoff can make the same date string convert to another date or century than on a default server; both may be deliberate, so check each with its owner.",
    "S69": "A remote login timeout of 0 lets linked server logins wait without a time-out unless a link sets its own; hand-set access check cache sizes can change permission-check CPU or memory use; check each with its owner.",
    "S70": "Media retention sets the default expiry of new backup sets, and max text repl size sets the LOB size limit for transactional replication and CDC; a change may still be pending, so check each with its owner.",
    "S71": "Automatic soft-NUMA disabled sets whether SQL Server splits large NUMA nodes at startup, and PH timeout sets how long full-text indexing waits to connect; a change may still be pending, so check each with its owner.",
    "S72": "ADR Cleaner Thread Count (used from SQL Server 2022) sets how many threads clean the persistent version store, and ADR Preallocation Factor how much of it is allocated ahead; check each with its owner.",
    "S73": "Allow polybase export lets PolyBase write data from this server to external storage, and hadoop connectivity is a legacy PolyBase Hadoop setting; a change may be pending, so check each with its owner.",
    "S74": "Tempdb metadata and backup algorithm selections merit owner review of memory, feature limits, workload and restore compatibility; a listing can include default MS_XPRESS or a pending change, not an observed fault.",
    "S75": "These Always Encrypted enclave and OPENROWSET statistics settings merit owner review; a change may be pending, enclave startup is not verified, and the OPENROWSET option's exact scope is undocumented.",
    "S76": "C2 auditing and Common Criteria settings affect audit storage, memory reuse and permission precedence; a change may be pending or required by policy, so review each with its owner rather than disabling it.",
    "S77": "This shows only whether the SQL Server version or platform rules out hybrid post-quantum TLS, and anything else is unknown.",
    "S78": "This lists the current connections by protocol value, encryption and transport, for context only.",
    "S79": "This lists the certificates and asymmetric keys in master for a cryptography inventory, for context only.",
    "D01": "Large tables without a clustered index may get slower to read and may waste disk space as rows change, unless they are staging tables by design.",
    "D02": "These indexes share the same key columns and may be duplicates, which may add avoidable work to every write and extra disk space until their full definitions are reviewed.",
    "D03": "These indexes may overlap, which may add write work and disk use that one index could cover; review their full definitions and usage before changing any.",
    "D04": "SQL Server cannot rely on these constraints, so some queries may run slower, and data that breaks the rules may already be stored.",
    "D05": "These indexes show recorded writes but no recorded reads in the stats available, so they may cost write time for no use; watch a full business cycle before removing any.",
    "D06": "This shows database file sizes, for context only.",
    "D07": "These database users point to logins that no longer exist on this server, so they are leftovers from a restore, move or dropped login that may hide old permissions.",
    "D08": "The guest user can connect here, so any login on this server without its own user can enter this database and use whatever rights guest and public hold.",
    "D09": "The transaction log is split into very many small pieces, usually from many tiny growths, which can make restarts, restores and backups of this database slower.",
    "D10": "At its last checkpoint SQL Server recorded a reason it could not reuse space in this database's transaction log; if that reason persists, the log can keep growing until the disk or file limit is hit and writes stop.",
    "D11": "Query Store is off, read-only, in error or not in the mode that was requested here, so new query and plan history may not be saved for later performance troubleshooting.",
    "D12": "Automatic statistics updates are off, some statistics are over a week old and past SQL Server's refresh point (plans may get slower), or this login could not read some statistics.",
    "D13": "This lists the certificates and asymmetric keys of each user database for a cryptography inventory, for context only.",
}


def risk_key(finding):
    """Sort key for a (check, where, rows) finding: area, then severity, then id, then place."""
    chk, where, _rows = finding
    return (AREA_RANK.get(chk.get("area"), len(AREA_RANK)), SEV_RANK.get(chk.get("severity", "info"), 3),
            chk["id"], where)


def top_findings(findings, n=3):
    """The n highest-risk findings. A check that fires in many databases counts once,
    at its first place, so one noisy check cannot fill the whole summary."""
    out, seen = [], set()
    for f in sorted(findings, key=risk_key):
        if f[0]["id"] in seen:
            continue
        seen.add(f[0]["id"])
        out.append(f)
        if len(out) == n:
            break
    return out
