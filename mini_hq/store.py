"""One synchronized SQLite connection; only Mini HQ metadata is persisted."""
import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

ACTIVE = ('QUEUED', 'RUNNING', 'WAITING_FOR_DEPENDENCY', 'APPROVAL_REQUIRED')
STATES = ('IDLE', *ACTIVE, 'SUCCESS', 'FAILED', 'DISABLED')


def utcnow():
    return datetime.now(timezone.utc).isoformat()


class Store:
    def __init__(self, directory, workflows, operations=None):
        self.directory = Path(directory).resolve()
        self.directory.mkdir(parents=True, exist_ok=True)
        (self.directory / 'logs').mkdir(exist_ok=True)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(self.directory / 'mini_hq.sqlite3', check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute('PRAGMA journal_mode=WAL')
        previous = self.db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='runs'").fetchone()
        version = self.db.execute('PRAGMA user_version').fetchone()[0]
        if previous and version < 3:
            prefix='pre_phase2_' if version<2 else 'pre_phase3a_'
            backup = self.directory/(prefix+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f')+'.sqlite3')
            target=sqlite3.connect(backup)
            try:
                self.db.backup(target)
            finally:
                target.close()
        self.db.executescript('''
          CREATE TABLE IF NOT EXISTS background_settings(key TEXT PRIMARY KEY,value TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS attention(id INTEGER PRIMARY KEY,run_id INTEGER UNIQUE,
            message TEXT NOT NULL,created_at TEXT NOT NULL,acknowledged_at TEXT);
          CREATE TABLE IF NOT EXISTS reconciliation(operation_id TEXT,context TEXT,decision TEXT,
            checked_at TEXT,PRIMARY KEY(operation_id,context));
          CREATE TABLE IF NOT EXISTS workflows(id TEXT PRIMARY KEY, definition TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS runs(
            id INTEGER PRIMARY KEY, workflow TEXT NOT NULL, mode TEXT NOT NULL,
            state TEXT NOT NULL, parameters TEXT NOT NULL, created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL, ended_at TEXT, progress INTEGER NOT NULL DEFAULT 0,
            message TEXT NOT NULL, error TEXT, result TEXT, approval TEXT NOT NULL DEFAULT 'none',
            parent_id INTEGER, dependency_id INTEGER, log_path TEXT NOT NULL DEFAULT '');
          CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, run_id INTEGER,
            workflow TEXT, mode TEXT, state TEXT, timestamp TEXT NOT NULL, level TEXT NOT NULL,
            message TEXT NOT NULL, data TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS schedules(workflow TEXT PRIMARY KEY, config TEXT NOT NULL,
            last_checked TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS schedule_slots(workflow TEXT, slot TEXT, outcome TEXT,
            PRIMARY KEY(workflow,slot));
          CREATE TABLE IF NOT EXISTS inspections(workflow TEXT PRIMARY KEY, run_id INTEGER,
            inspected_at TEXT NOT NULL, result TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS run_dependencies(run_id INTEGER, dependency_id INTEGER,
            requirement TEXT NOT NULL, PRIMARY KEY(run_id,dependency_id));
          CREATE TABLE IF NOT EXISTS operations(id TEXT PRIMARY KEY, definition TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS operation_schedules(operation_id TEXT PRIMARY KEY, config TEXT NOT NULL,
            last_checked TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS operation_inspections(operation_id TEXT,season INTEGER,week INTEGER,
            phase TEXT NOT NULL DEFAULT '',run_id INTEGER,inspected_at TEXT NOT NULL,result TEXT NOT NULL,
            PRIMARY KEY(operation_id,season,week,phase));
        ''')
        columns = {row[1] for row in self.db.execute('PRAGMA table_info(runs)')}
        with self.db:
            for name, definition in [('operation_id','TEXT'),('progress_kind',"TEXT NOT NULL DEFAULT 'unknown'"),
                                      ('completed_units','INTEGER'),('total_units','INTEGER'),
                                      ('trigger',"TEXT NOT NULL DEFAULT 'manual'"),('started_at','TEXT'),
                                      ('queued_at','TEXT'),('verification_state',"TEXT NOT NULL DEFAULT 'unknown'"),
                                      ('input_references',"TEXT NOT NULL DEFAULT '[]'")]:
                if name not in columns:
                    self.db.execute(f'ALTER TABLE runs ADD COLUMN {name} {definition}')
            self.db.execute('DROP INDEX IF EXISTS one_active')
            self.db.execute("CREATE UNIQUE INDEX IF NOT EXISTS one_active_department ON runs(workflow,mode) WHERE operation_id IS NULL AND state IN ('QUEUED','RUNNING','WAITING_FOR_DEPENDENCY','APPROVAL_REQUIRED')")
            self.db.execute("CREATE UNIQUE INDEX IF NOT EXISTS one_active_operation ON runs(operation_id,mode) WHERE operation_id IS NOT NULL AND state IN ('QUEUED','RUNNING','WAITING_FOR_DEPENDENCY','APPROVAL_REQUIRED')")
            if version < 2:
                self.db.execute("UPDATE runs SET progress_kind='simulated' WHERE mode='demo'")
            self.db.execute('PRAGMA user_version=3')
        if operations is None:
            from .config import load_operations
            operations = load_operations()
        with self.db:
            for workflow in workflows:
                self.db.execute('INSERT OR REPLACE INTO workflows VALUES(?,?)',
                                (workflow['id'], json.dumps(workflow)))
                self.db.execute('INSERT OR IGNORE INTO schedules VALUES(?,?,?)',
                                (workflow['id'], json.dumps(workflow['schedule']), utcnow()))
            for op in operations:
                self.db.execute('INSERT OR REPLACE INTO operations VALUES(?,?)',(op['id'],json.dumps(op)))
                self.db.execute('INSERT OR IGNORE INTO operation_schedules VALUES(?,?,?)',
                                (op['id'],json.dumps(op['schedule']),utcnow()))

    def rows(self, sql, parameters=()):
        with self.lock:
            return [dict(row) for row in self.db.execute(sql, parameters).fetchall()]

    def execute(self, sql, parameters=()):
        with self.lock, self.db:
            return self.db.execute(sql, parameters).lastrowid

    def event(self, run, message, level='INFO', data=None):
        data = data or {}
        timestamp = utcnow()
        with self.lock:
            self.execute('INSERT INTO events(run_id,workflow,mode,state,timestamp,level,message,data) '
                         'VALUES(?,?,?,?,?,?,?,?)', (run.get('id'), run.get('workflow'), run.get('mode'),
                         run.get('state'), timestamp, level, message, json.dumps(data)))
            if run.get('log_path'):
                record = dict(timestamp=timestamp, level=level, mode=run['mode'],
                              workflow=run['workflow'], run_id=run['id'], state=run['state'],
                              message=message, data=data)
                with Path(run['log_path']).open('a', encoding='utf-8') as stream:
                    stream.write(json.dumps(record) + '\n')

    def run(self, run_id):
        return self.rows('SELECT * FROM runs WHERE id=?', (run_id,))[0]

    def recent(self, limit=150):
        return self.rows('SELECT * FROM runs ORDER BY id DESC LIMIT ?', (limit,))

    def recover(self, preserve_pending=False):
        for run in self.rows("SELECT * FROM runs WHERE state IN ('QUEUED','RUNNING','WAITING_FOR_DEPENDENCY')"):
            if run['mode']=='real' and json.loads(run['parameters']).get('launcher')=='subprocess':
                if run['state']=='QUEUED' and not run.get('started_at'):
                    continue
                self.transition(run['id'],'FAILED','Interrupted; producer process outcome unknown',
                    error='Occurrence consumed; inspect producer ownership before conflicting work',
                    result=dict(launcher='subprocess',execution_state='interrupted',execution_verified=False))
                continue
            if run['mode']=='real' and run.get('operation_id') in ('refresh_rankings_sources','refresh_injury_data','prepare_injury_stories'):
                params=json.loads(run['parameters'])
                if preserve_pending and run['state']=='QUEUED' and not params.get('execution_context') and not run.get('started_at'):
                    self.event(run,'Pending data request retained for fresh authority/occurrence/dependency checks')
                    continue
                self.execute("UPDATE runs SET verification_state='review_required' WHERE id=?",(run['id'],))
                self.transition(run['id'],'FAILED','HOLD: interrupted data request; reconcile child and producer claim',
                    error='Never replay a data writer after interruption',
                    result=dict(execution_verified=False,execution_state='review_required',retry_safe=False))
                continue
            if run['mode']=='real' and run.get('operation_id')=='refresh_player_profiles':
                params=json.loads(run['parameters'])
                if preserve_pending and run['state']=='QUEUED' and not params.get('execution_context') and not run.get('started_at') and not params.get('manual_acceptance'):
                    self.event(run,'Pending season-wide profile request retained; authorization must be checked again')
                    continue
                self.execute("UPDATE runs SET verification_state='review_required' WHERE id=?",(run['id'],))
                self.transition(run['id'], 'FAILED', 'HOLD: interrupted profile request; child/publication state requires review',
                    error='Do not retry or release producer locks; inspect retained request UUID, context and child events',
                    result=dict(execution_verified=False, execution_state='review_required', retry_safe=False,
                                retained_result=json.loads(run['result']) if run.get('result') else None))
                continue
            if preserve_pending and run['state']!='RUNNING' and (run['mode'] in ('demo','read_only') or
                    run.get('operation_id')=='refresh_weekly_data' and run['mode']=='real'):
                self.event(run,'Pending request retained for eligibility reevaluation after restart')
                continue
            self.transition(run['id'], 'FAILED', 'Interrupted before verified completion', error='Application interrupted')

    def setting(self,key,default=None):
        rows=self.rows('SELECT value FROM background_settings WHERE key=?',(key,))
        return json.loads(rows[0]['value']) if rows else default

    def enqueue_operation(self, operation, parameters, slot, trigger, parent_id=None):
        """One transaction binds an occurrence to its run; no producer claim table."""
        now=utcnow()
        with self.lock, self.db:
            existing=self.db.execute('SELECT outcome FROM schedule_slots WHERE workflow=? AND slot=?',
                (operation['id'],slot)).fetchone()
            if existing:
                return int(existing['outcome'])
            # Existing UNIQUE active-operation index also protects other submitters.
            cursor=self.db.execute('''INSERT INTO runs(workflow,mode,state,parameters,created_at,
                updated_at,message,parent_id,operation_id,progress_kind,trigger,queued_at)
                VALUES(?,'real','QUEUED',?,?,?,?,?,?,'unknown',?,?)''',
                (operation['department'],json.dumps(parameters),now,now,'Scheduled operation queued',
                 parent_id,operation['id'],trigger,now))
            run_id=cursor.lastrowid
            self.db.execute('UPDATE runs SET log_path=? WHERE id=?',
                (str(self.directory/'logs'/f'run_{run_id:06d}.jsonl'),run_id))
            self.db.execute('INSERT INTO schedule_slots VALUES(?,?,?)',(operation['id'],slot,str(run_id)))
            if parent_id is not None:
                self.db.execute('INSERT INTO run_dependencies VALUES(?,?,?)',
                    (run_id,parent_id,'Successful 2004; same reporting week and phase'))
        return run_id

    def set_setting(self,key,value):
        self.execute('INSERT OR REPLACE INTO background_settings VALUES(?,?)',(key,json.dumps(value)))

    def problems(self):
        return self.rows('SELECT * FROM attention WHERE acknowledged_at IS NULL ORDER BY id DESC')

    def problem(self,message):
        with self.lock:
            if not self.rows('SELECT id FROM attention WHERE message=? AND acknowledged_at IS NULL',(message,)):
                self.execute('INSERT INTO attention(message,created_at) VALUES(?,?)',(message,utcnow()))

    def acknowledge(self,issue_id):
        self.execute('UPDATE attention SET acknowledged_at=? WHERE id=?',(utcnow(),issue_id))

    def transition(self, run_id, state, message, progress=None, error=None, result=None, approval=None,
                   progress_kind=None, completed_units=None, total_units=None):
        if state not in STATES:
            raise ValueError('Unknown state')
        with self.lock:
            fields = dict(state=state, message=message, updated_at=utcnow())
            if state=='RUNNING' and not self.run(run_id).get('started_at'):
                fields['started_at']=utcnow()
            if state in ('SUCCESS', 'FAILED', 'DISABLED'):
                fields['ended_at'] = utcnow()
                previous=self.run(run_id)
                if previous['mode']=='real':
                    result=dict(result or {}, execution_state=(result or {}).get('execution_state','interrupted_or_failed' if state=='FAILED' else 'completed'),
                                execution_verified=(result or {}).get('execution_verified',False))
                    result['elapsed_seconds']=((result.get('execution') or {}).get('elapsed_seconds')
                        if result.get('launcher')=='subprocess' and result.get('execution') else
                        (datetime.fromisoformat(fields['ended_at'])-datetime.fromisoformat(previous['started_at'])).total_seconds() if previous.get('started_at') else 0)
            for name, value in dict(progress=progress, error=error, result=json.dumps(result) if result is not None else None,
                                    approval=approval,progress_kind=progress_kind,completed_units=completed_units,total_units=total_units).items():
                if value is not None:
                    fields[name] = value
            self.execute('UPDATE runs SET ' + ','.join(k+'=?' for k in fields) + ' WHERE id=?',
                         (*fields.values(), run_id))
            run = self.run(run_id)
            if state=='FAILED':
                self.execute('INSERT OR IGNORE INTO attention(run_id,message,created_at) VALUES(?,?,?)',
                    (run_id,message+(': '+error if error else ''),utcnow()))
            self.event(run, message, 'ERROR' if error else 'INFO', dict(progress=run['progress'], result=result))

    def save_inspection(self, run, result):
        parameters=json.loads(run['parameters'])
        if run.get('operation_id'):
            if any(result.get(key,parameters[key])!=parameters[key] for key in ('season','week')) or result.get('operation_id',run['operation_id'])!=run['operation_id']:
                raise ValueError('Inspection identity does not match the requested operation/period')
            self.execute('INSERT OR REPLACE INTO operation_inspections VALUES(?,?,?,?,?,?,?)',
                (run['operation_id'],parameters['season'],parameters['week'],parameters.get('phase') or '',
                 run['id'],utcnow(),json.dumps(result)))
        else:
            self.execute('INSERT OR REPLACE INTO inspections VALUES(?,?,?,?)',
                (run['workflow'],run['id'],utcnow(),json.dumps(result)))

    def close(self):
        with self.lock:
            self.db.close()
