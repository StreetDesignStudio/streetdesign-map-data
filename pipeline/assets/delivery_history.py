"""Private, append-only delivery snapshots. No credentials, evidence files or notes."""
import os
import sqlite3
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from contextlib import closing
from placement import digest, encode, parse, require

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run INTEGER PRIMARY KEY, recorded_utc TEXT NOT NULL,
    prior TEXT, snapshot TEXT NOT NULL, seal TEXT UNIQUE NOT NULL, summary TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS steps (
    run INTEGER REFERENCES runs, position INTEGER, step TEXT,
    outcome TEXT NOT NULL, action TEXT NOT NULL, intermediate TEXT NOT NULL,
    impact TEXT NOT NULL, evidence TEXT NOT NULL, blocker TEXT NOT NULL,
    next_action TEXT NOT NULL, PRIMARY KEY(run,step), UNIQUE(run, position));
CREATE TABLE IF NOT EXISTS changes (
    run INTEGER REFERENCES runs, stream TEXT, item TEXT,
    previous TEXT, current TEXT, reason TEXT NOT NULL,
    PRIMARY KEY(run,stream,item));
CREATE INDEX IF NOT EXISTS history ON changes(stream,item,run);
CREATE VIEW IF NOT EXISTS latest_steps AS
    SELECT * FROM steps WHERE run=(SELECT max(run) FROM runs) ORDER BY position;
CREATE VIEW IF NOT EXISTS latest_records AS
    SELECT stream,item,current AS details,run AS changed_in FROM changes AS a
    WHERE current IS NOT NULL AND NOT EXISTS
    (SELECT 1 FROM changes AS b WHERE b.stream=a.stream AND b.item=a.item AND b.run>a.run);
"""
COLUMNS = ('step','outcome','action','intermediate','impact','evidence','blocker','next_action')


def safe_private(path, run):
    here = Path(__file__).resolve().parents[2]
    resolved = Path(path).resolve()
    require(not any(x.lower() in {'public','www','wwwroot','public_html','htdocs','_site'}
                    for x in resolved.parts) and not resolved.is_relative_to(here) and
            not resolved.is_relative_to((Path(run)/'public').resolve()),
            'Keep delivery data outside the repository and public output')
    return resolved


def change_rows(old, new, baseline):
    # A missing input is a loss of evidence, never a completed task.
    for key in sorted(old.keys() | new.keys()):
        before, after = old.get(key), new.get(key)
        if before == after:
            continue
        event = 'updated'
        if before is None:
            event = 'baseline' if baseline else 'added'
        elif after is None:
            event = 'absent_from_run'
        elif before.get('complete') is True and after.get('complete') is not True:
            event = 'reopened'
        elif before.get('complete') is False and after.get('complete') is True:
            event = 'passed_check'
        elif before.get('version') != after.get('version'):
            event = 'version_changed'
        yield (*key, before, after, event)


def fingerprint(summary, steps, records):
    return digest([summary, steps, [(k, v) for k,v in sorted(records.items())]])


def recover(db):
    """Verify the complete chain before comparing. Never derive approval from history."""
    previous, records, last, previous_date = None, {}, None, None
    for run, stamp, parent, snapshot, seal, summary in db.execute('SELECT * FROM runs ORDER BY run'):
        require(parent == previous and seal == digest([run, stamp, parent, snapshot]),
                'Broken delivery history')
        steps = [dict(zip(COLUMNS,r[2:],strict=True)) for r in db.execute(
            'SELECT * FROM steps WHERE run=? ORDER BY position',(run,))]
        for _,kind,item,before,after,event in db.execute(
                'SELECT * FROM changes WHERE run=? ORDER BY stream,item',(run,)):
            key = kind,item
            require((parse(before) if before else None) == records.get(key), 'Broken record history')
            a = {key:parse(before)} if before else {}
            b = {key:parse(after)} if after else {}
            require(list(change_rows(a,b,previous is None)) == [
                (kind,item,a.get(key),b.get(key),event)], 'Bad change classification')
            if after:
                records[key]=b[key]
            else:
                del records[key]
        state = parse(summary)
        require(fingerprint(state, steps, records) == snapshot, 'Changed delivery checkpoint')
        previous, last, previous_date = seal, snapshot, state['as_of']
    return previous, last, records, previous_date


def delta(db, run):
    return {k+'/'+why:n for k,why,n in db.execute(
        'SELECT stream,reason,count(*) FROM changes WHERE run=? GROUP BY stream,reason',(run,))}


def checkpoint(path, summary, steps, records):
    """Readers see a complete committed run or the previous one. Retries are idempotent."""
    require(records and steps and all(set(row)==set(COLUMNS) and
            row['outcome'] in {'PASS','BLOCKED','FAIL','NOT RUN'} and
            all(isinstance(x,str) and x.strip() for x in row.values()) for row in steps),
            'An outcome step needs an action, intermediate result, impact and evidence')
    require(len({r['step'] for r in steps}) == len(steps), 'Repeated outcome step')
    path = Path(path)
    path.parent.mkdir(parents=True,exist_ok=True)
    if not path.exists():
        with os.fdopen(os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),'wb'):
            pass
    snapshot = fingerprint(summary,steps,records)
    with closing(sqlite3.connect(path, timeout=60)) as db, db:
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('PRAGMA foreign_keys=ON')
        db.executescript(SCHEMA)
        db.execute('BEGIN IMMEDIATE')
        parent, last, prior, previous_date = recover(db)
        # A missing correction ledger must not silently restore an old absence.
        # Pending proposals are append-only for this pinned source edition.
        for key,previous in prior.items():
            if key[0]=='correction':
                require(records.get(key)==previous,'Pending correction omitted or rewritten')
        require(not previous_date or summary['as_of']>=previous_date, 'Out-of-order checkpoint')
        seq = db.execute('SELECT coalesce(max(run),0) FROM runs').fetchone()[0]
        if snapshot == last:
            return dict(run=seq, seal=parent, repeated=True, delta=delta(db,seq))
        seq += 1
        stamp = datetime.now(timezone.utc).isoformat()
        seal = digest([seq, stamp, parent, snapshot])
        db.execute('INSERT INTO runs VALUES (?,?,?,?,?,?)',
                   (seq,stamp,parent,snapshot,seal,encode(summary).decode()))
        db.executemany('INSERT INTO steps VALUES (?,?,?,?,?,?,?,?,?,?)',
            ((seq,i,*(s[k] for k in COLUMNS)) for i,s in enumerate(steps,1)))
        events = Counter()
        def changes():
            for source,item,before,after,why in change_rows(prior,records,parent is None):
                events[source+'/'+why]+=1
                yield (seq,source,item,encode(before).decode() if before else None,
                       encode(after).decode() if after else None,why)
        db.executemany('INSERT INTO changes VALUES (?,?,?,?,?,?)',changes())
    return dict(run=seq, seal=seal, repeated=False, delta=dict(events))
