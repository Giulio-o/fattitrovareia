"""One private report per verified sandbox order; no email or external delivery."""
from hashlib import sha256
import re
import secrets

RECOVERY = re.compile(r'[A-Za-z0-9_-]{43}')

def issue_code():
    return secrets.token_urlsafe(32)

def digest(code):
    return sha256(code.encode('ascii')).hexdigest()

def initialize(cx):
    cx.execute('''CREATE TABLE IF NOT EXISTS report_access (
        order_id TEXT PRIMARY KEY REFERENCES orders(id), token_hash TEXT UNIQUE NOT NULL)''')
    cx.execute('''CREATE TABLE IF NOT EXISTS reports (
        order_id TEXT PRIMARY KEY REFERENCES orders(id), content TEXT)''')

def register(cx, oid, code):
    cx.execute('INSERT INTO report_access VALUES (?,?)', (oid,digest(code)))

def status(cx, code):
    if not isinstance(code,str) or not RECOVERY.fullmatch(code):
        return None
    return cx.execute('''SELECT o.*,r.content FROM report_access a
                         JOIN orders o ON o.id=a.order_id LEFT JOIN reports r ON r.order_id=o.id
                         WHERE a.token_hash=?''',(digest(code),)).fetchone()

def ensure_job(cx, oid):
    cx.execute('INSERT OR IGNORE INTO reports (order_id) VALUES (?)',(oid,))

def publish(cx, oid, content):
    if not re.fullmatch(r'[0-9a-f]{32}',oid) or not content.strip() or len(content.encode())>16000:
        return 400
    cx.execute('BEGIN IMMEDIATE')
    row=cx.execute('''SELECT o.state, r.order_id, r.content FROM orders o
                      LEFT JOIN reports r ON r.order_id=o.id WHERE o.id=?''',(oid,)).fetchone()
    if not row:
        return 404
    if row['state']!='paid' or not row['order_id']:
        return 409
    if row['content'] is not None:
        return 200 if row['content']==content else 409
    cx.execute('UPDATE reports SET content=? WHERE order_id=?',(content,oid))
    return 200
