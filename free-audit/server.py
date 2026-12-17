"""Private-first pilot. Reverse proxy limits are required before public exposure."""
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from html import escape
from urllib.parse import urlsplit
import os
from pathlib import Path
import ssl
import threading
import time

from audit import ScanError, diagnose, fetch, page_url

ROOT=Path(__file__).resolve().parent
WORKERS=ThreadPoolExecutor(4,thread_name_prefix='page-check')
SLOTS=threading.BoundedSemaphore(4)
WINDOW=threading.Lock()
LIMITS={}
MAX_CLIENTS=1200

def allow(peer, now):
    with WINDOW:
        if len(LIMITS)>=MAX_CLIENTS or len(LIMITS)%64==0:
            for k,v in tuple(LIMITS.items()):
                if now-v[0]>=60: LIMITS.pop(k,None)
        start,count=LIMITS.get(peer,(now,0))
        if now-start>=60: start,count=now,0
        if count>=18 or (peer not in LIMITS and len(LIMITS)>=MAX_CLIENTS):
            return False
        LIMITS[peer]=(start,count+1)
        return True

def bounded(url, reader):
    if not SLOTS.acquire(blocking=False):
        raise ScanError('Ci sono già controlli in corso. Riprova tra poco.')
    try: task=WORKERS.submit(reader,url)
    except BaseException:
        SLOTS.release()
        raise
    task.add_done_callback(lambda _: SLOTS.release())
    try: return diagnose(*task.result(timeout=9))
    except FutureTimeout: raise ScanError('Il sito ha impiegato troppo tempo a rispondere.') from None

def checkout_url(value):
    if not value: return ''
    p=urlsplit(value)
    if (p.hostname and not p.username and not p.password and '%' not in p.netloc
        and not p.query and not p.fragment and p.path in ('','/')
        and (p.scheme=='https' or (p.scheme=='http' and p.hostname in ('localhost','127.0.0.1')))):
        return value.rstrip('/')+'/'
    raise ValueError('FT_AUDIT_OFFER_URL richiede un’origine HTTPS di staging o localhost.')

def handler(origin, reader=fetch, offer_url=''):
    offer_url=checkout_url(offer_url)

    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            self.request.settimeout(4)
            super().setup()
        def log_message(self,*args):
            pass
        def emit(self,status,body,mime):
            self.send_response(status)
            self.send_header('Content-Type',mime)
            self.send_header('Content-Length',str(len(body)))
            self.send_header('Cache-Control','no-store')
            self.send_header('X-Content-Type-Options','nosniff')
            self.send_header('Referrer-Policy','no-referrer')
            self.send_header('X-Robots-Tag','noindex')
            self.send_header('Content-Security-Policy',"default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'")
            self.end_headers(); self.wfile.write(body)
        def output(self,status,obj):
            self.emit(status,json.dumps(obj,ensure_ascii=False).encode(), 'application/json; charset=utf-8')
        def do_GET(self):
            routes={'/':('index.html','text/html'),'/check.js':('check.js','application/javascript'),'/handoff.js':('handoff.js','application/javascript'),
                    '/style.css':('style.css','text/css')}
            if self.path not in routes: return self.output(404,{'error':'Percorso non disponibile.'})
            name,mime=routes[self.path]
            body=(ROOT/name).read_bytes()
            if name=='index.html':
                body=body.replace(b'%%OFFER_URL%%',escape(offer_url,quote=True).encode())
            self.emit(200,body,mime+'; charset=utf-8')
        def do_POST(self):
            if self.path!='/check': return self.output(404,{'error':'Percorso non disponibile.'})
            if self.headers.get('Origin')!=origin: return self.output(403,{'error':'Richiesta non consentita.'})
            if not allow(self.client_address[0],time.monotonic()):
                return self.output(429,{'error':'Troppi controlli. Riprova tra un minuto.'})
            if self.headers.get_content_type()!='application/json':
                return self.output(415,{'error':'Formato non riconosciuto.'})
            try:
                n=int(self.headers.get('Content-Length','0'))
                if self.headers.get('Transfer-Encoding') or not 1<=n<=2048: raise ValueError()
                payload=json.loads(self.rfile.read(n))
                if not isinstance(payload,dict) or set(payload)!= {'url'}: raise ValueError()
                url=page_url(payload['url'])
            except (ValueError,TypeError,TimeoutError,ScanError):
                return self.output(400,{'error':'Inserisci l’indirizzo pubblico di una pagina, senza parametri.'})
            try: self.output(200,bounded(url,reader))
            except ScanError as ex: self.output(422,{'error':str(ex)})
            except (OSError,ssl.SSLError,ValueError):
                self.output(422,{'error':'Non ho potuto leggere la pagina in modo affidabile. Verifica l’indirizzo e riprova.'})
    return Handler

class Server(ThreadingHTTPServer):
    daemon_threads=True
    request_queue_size=12
    pool=threading.BoundedSemaphore(16)
    def process_request(self,request,address):
        if not self.pool.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try: super().process_request(request,address)
        except BaseException:
            self.pool.release()
            raise
    def process_request_thread(self,request,address):
        try: super().process_request_thread(request,address)
        finally: self.pool.release()

def main():
    port=int(os.environ.get('FT_AUDIT_PORT','8099'))
    bind=os.environ.get('FT_AUDIT_BIND','127.0.0.1')
    origin=os.environ.get('FT_AUDIT_ORIGIN',f'http://127.0.0.1:{port}')
    Server((bind,port),handler(origin,offer_url=os.environ.get('FT_AUDIT_OFFER_URL',''))).serve_forever()

if __name__=='__main__': main()
