"""Local delivery guard. Reserve before SMTP and never retry an uncertain handoff."""
import json
import re
import sqlite3
from contextlib import contextmanager, closing
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit
from extractor import EMAIL

def address(raw):
    s=raw.strip().casefold()
    if not EMAIL.fullmatch(s) or '..' in s or s.startswith('.') or s.split('@')[0].endswith('.'):
        raise ValueError('Invalid mailbox')
    return s

def source_key(url):
    if not isinstance(url,str): return ''
    u=urlsplit(url)
    if u.scheme not in ('http','https') or not u.hostname or not u.path.strip('/'): return ''
    host=u.hostname.removeprefix('www.')
    return host+u.path.rstrip('/')

@contextmanager
def exclusive(folder):
    with closing(sqlite3.connect(folder/'run.sqlite',timeout=0)) as gate:
        try: gate.execute('BEGIN IMMEDIATE')
        except sqlite3.OperationalError as ex:
            raise RuntimeError('Another run is active or the output folder is locked.') from ex
        with closing(sqlite3.connect(folder/'delivery.sqlite')) as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS claims(
              mailbox TEXT, kind TEXT, source TEXT, mid TEXT, stamp TEXT, state TEXT,
              PRIMARY KEY(mailbox,kind));
            CREATE UNIQUE INDEX IF NOT EXISTS one_post ON claims(source)
              WHERE source!='' AND kind='initial';
            CREATE TABLE IF NOT EXISTS events(stamp TEXT, mailbox TEXT, kind TEXT, decision TEXT);
            """)
            yield db

def record(db,now,mail,kind,status):
    with db:
        db.execute('INSERT INTO events VALUES(?,?,?,?)',(now.isoformat(),mail,kind,status))

def reserve(db,job,kind,mid,now):
    with db:
        db.execute("INSERT INTO claims VALUES(?,?,?,?,?,'Check Sent')",
            (job['email'],kind,source_key(job.get('url')),mid,now.isoformat()))

def finish(db,mail,kind,status):
    with db:
        db.execute('UPDATE claims SET state=? WHERE mailbox=? AND kind=?',(status,mail,kind))

def decision(db,job,history,kind,blocked,now,days):
    mail=job['email']
    if mail in blocked or '@'+mail.split('@')[1] in blocked: return 'Do not contact'
    row=next((r for r in history if r['email']==mail),None)
    if row and row['replied']=='1': return 'Replied'
    prior=db.execute('SELECT state FROM claims WHERE mailbox=? AND kind=?',(mail,kind)).fetchone()
    if prior and prior[0]=='Check Sent': return 'Check Sent'
    if kind=='initial':
        if row or prior: return 'Already contacted'
        key=source_key(job.get('url'))
        if key and db.execute("SELECT 1 FROM claims WHERE source=? AND kind='initial'",(key,)).fetchone():
            return 'Repeated post'
    else:
        if not row: return 'No original'
        if row['followed'] or prior: return 'Reminder already sent'
        if now < datetime.fromisoformat(row['sent'])+timedelta(days=days): return 'Waiting'
    return 'Ready'

def dashboard(folder,rows,mode,now):
    data=json.dumps([dict(title=mode,stamp=now.isoformat(),rows=rows)],ensure_ascii=True).replace('<','\\u003c')
    html=Path(__file__).with_name('review.html').read_text(encoding='utf8')
    (folder/'review.html').write_text(html.replace('/*DATA*/[]',data),encoding='utf8')
    (folder/'review.json').write_text(data,encoding='utf8')
