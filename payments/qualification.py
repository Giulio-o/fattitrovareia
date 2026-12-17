"""Sandbox-only approval queue for one-page publish-and-retest work."""
import hashlib
import re
import secrets
import time

PUBLISHERS = {'team': 'Noi, con accesso da redattore concordato',
              'webmaster': 'Il webmaster del cliente, con pubblicazione concordata'}
TTL = 14 * 86400
EDITOR_TTL = 48 * 3600

def initialize(cx):
    cx.execute("""CREATE TABLE IF NOT EXISTS work_requests (
        id TEXT PRIMARY KEY, code_hash TEXT UNIQUE NOT NULL, page TEXT NOT NULL,
        service TEXT NOT NULL, area TEXT NOT NULL, created INTEGER NOT NULL,
        decision TEXT NOT NULL DEFAULT 'pending',
        publisher TEXT, decided INTEGER, editor_confirmed INTEGER NOT NULL DEFAULT 0)""")

    if 'editor_confirmed' not in {col[1] for col in cx.execute("PRAGMA table_info(work_requests)")}:
        cx.execute("ALTER TABLE work_requests ADD COLUMN editor_confirmed INTEGER NOT NULL DEFAULT 0")

def request(cx, ref, scope):
    code = secrets.token_urlsafe(32)
    cx.execute("""INSERT INTO work_requests
                  (id,code_hash,page,service,area,created) VALUES (?,?,?,?,?,?)""",
               (ref, hashlib.sha256(code.encode()).hexdigest(), scope['page'],
                scope['service'], scope['area'], int(time.time())))
    return code

def lookup(cx, code):
    if not re.fullmatch(r'[A-Za-z0-9_-]{43}', code):
        return None
    return cx.execute("""SELECT r.id,r.page,r.service,r.area,r.decision,r.publisher,r.decided,r.editor_confirmed,
                         o.order_id FROM work_requests r LEFT JOIN order_scope o
                         ON o.review_id='work:' || r.id WHERE r.code_hash=?""",
                      (hashlib.sha256(code.encode()).hexdigest(),)).fetchone()

def pending(cx):
    return cx.execute("""SELECT id,page,service,area FROM work_requests
                       WHERE decision='pending' ORDER BY created,id LIMIT 100""").fetchall()

def decide(cx, ref, decision, publisher, editor_confirmed):
    if not re.fullmatch(r'[0-9a-f]{32}', ref) or not (
        (decision == 'approved' and publisher in PUBLISHERS
         and (publisher!='team' or editor_confirmed is True)) or
        (decision == 'declined' and publisher == '')):
        return 400
    row = cx.execute('SELECT decision,publisher,editor_confirmed FROM work_requests WHERE id=?', (ref,)).fetchone()
    if not row:
        return 404
    if row['decision']=='approved' and row['publisher']==publisher=='team' and decision=='approved' and not row['editor_confirmed']:
        updated=cx.execute("""UPDATE work_requests SET editor_confirmed=1, decided=? WHERE id=?
                              AND decision='approved' AND publisher='team' AND editor_confirmed=0
                              AND NOT EXISTS (SELECT 1 FROM order_scope WHERE review_id='work:' || ?)""",
                           (int(time.time()),ref,ref))
        return 200 if updated.rowcount else 409
    if row['decision'] != 'pending':
        return 200 if (row['decision'], row['publisher']) == (decision,publisher) else 409
    updated = cx.execute("""UPDATE work_requests SET decision=?,publisher=?,decided=?,editor_confirmed=?
                            WHERE id=? AND decision='pending'""",
                         (decision,publisher,int(time.time()),int(publisher=='team' and editor_confirmed),ref))
    return 200 if updated.rowcount else 409

def current(row):
    return bool(row and row['decision']=='approved' and row['decided'] is not None
                and (row['publisher'] in PUBLISHERS)
                and (row['publisher']!='team' or row['editor_confirmed']==1)
                and 0 <= int(time.time()) - row['decided'] <= (EDITOR_TTL if row['publisher']=='team' else TTL))
