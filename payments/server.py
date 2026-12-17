"""Private FattiTrovareIA checkout pilot. Sandbox only."""
import base64
import hmac
import html
from pathlib import Path
from http.cookies import SimpleCookie, CookieError
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import re
import secrets
import sqlite3
import intake
import qualification as work
from contextlib import contextmanager
from urllib.parse import parse_qs, urlsplit

from providers import PayPal, Stripe, Upstream, euros, signed_stripe, verified_paypal, verified_stripe

import fulfillment as reports

OFFERS = {'correzioni': (2990, 'Correzioni scritte'),
          'intervento': (14900, 'Una pagina e nuovo test')}

class NotApproved(ValueError):
    pass

class App:
    def __init__(self, path, base, access, stripe=None, paypal=None, webhook=''):
        p = urlsplit(base)
        if not (p.hostname and not p.username and not p.password and not p.path and not p.query
                and not p.fragment and (p.scheme == 'https' or
                (p.scheme == 'http' and p.hostname in ('localhost','127.0.0.1')))):
            raise ValueError('FT_ORIGIN richiede HTTPS o localhost, senza percorso.')
        if len(access) < 20 or not access.isascii():
            raise ValueError('FT_ACCESS deve essere un segreto ASCII di almeno 20 caratteri.')
        self.path, self.base, self.webhook = path, base, webhook
        self.review_key = hmac.digest(access.encode(),b'fatti-intake-v1','sha256')
        self.auth = b'Basic ' + base64.b64encode(('pilot:' + access).encode())
        self.providers = {k:v for k,v in [('stripe', stripe), ('paypal', paypal)] if v}
        with self.db() as cx:
            cx.execute('''CREATE TABLE IF NOT EXISTS orders
                          (id TEXT PRIMARY KEY, provider TEXT NOT NULL, provider_id TEXT,
                           offer TEXT NOT NULL, amount INTEGER NOT NULL,
                           state TEXT NOT NULL DEFAULT 'pending',
                           UNIQUE(provider, provider_id))''')
            reports.initialize(cx)
            work.initialize(cx)
            cx.execute("CREATE TABLE IF NOT EXISTS order_scope (order_id TEXT PRIMARY KEY REFERENCES orders(id), review_id TEXT UNIQUE NOT NULL, page TEXT NOT NULL, service TEXT NOT NULL, area TEXT NOT NULL)")

    @contextmanager
    def db(self):
        cx = sqlite3.connect(self.path, timeout=5)
        cx.row_factory = sqlite3.Row
        try:
            with cx:
                yield cx
        finally:
            cx.close()

    def find(self, key):
        with self.db() as cx:
            return cx.execute('SELECT * FROM orders WHERE id=?', (key,)).fetchone()

    def report_status(self, code):
        with self.db() as cx:
            return reports.status(cx,code)

    def publish_report(self, oid, content):
        with self.db() as cx:
            return reports.publish(cx,oid,content)

    def scope(self,oid):
        with self.db() as cx:
            return cx.execute('SELECT page,service,area FROM order_scope WHERE order_id=?',(oid,)).fetchone()

    def request_work(self, review_id, scope):
        with self.db() as cx:
            return work.request(cx,review_id,scope)

    def work_status(self, code):
        with self.db() as cx:
            return work.lookup(cx,code)

    def pending_work(self):
        with self.db() as cx:
            return work.pending(cx)

    def decide_work(self, ref, decision, publisher, editor_confirmed):
        with self.db() as cx:
            return work.decide(cx,ref,decision,publisher,editor_confirmed)

    def create(self, provider, offer, scope, review_id, work_code=''):
        oid = secrets.token_hex(16)
        code = reports.issue_code()
        amount, label = OFFERS[offer]
        with self.db() as cx:
            cx.execute('BEGIN IMMEDIATE')
            if offer=='intervento':
                case=work.lookup(cx,work_code)
                if not work.current(case):
                    raise NotApproved()
                scope={k:case[k] for k in intake.FIELDS}
                review_id='work:'+case['id']
            cx.execute('INSERT INTO orders (id,provider,offer,amount) VALUES (?,?,?,?)',
                       (oid, provider, offer, amount))
            cx.execute('INSERT INTO order_scope VALUES (?,?,?,?,?)',
                       (oid,review_id,scope['page'],scope['service'],scope['area']))
            reports.register(cx,oid,code)
        pid, url = self.providers[provider].create({'id': oid, 'amount': amount, 'label': label}, self.base)
        with self.db() as cx:
            cx.execute('UPDATE orders SET provider_id=? WHERE id=?', (pid, oid))
        return url,oid,code

    def paid(self, order, obj):
        checker = verified_stripe if order['provider'] == 'stripe' else verified_paypal
        if not checker(obj, order):
            return False
        with self.db() as cx:
            cx.execute("UPDATE orders SET state='paid' WHERE id=? AND state='pending'", (order['id'],))
            reports.ensure_job(cx,order['id'])
        return True

    def stripe_event(self, raw, header):
        if not signed_stripe(raw, header, self.webhook):
            return 400
        event = json.loads(raw)
        if event.get('livemode') is not False:
            return 400
        if event.get('type') not in ('checkout.session.completed', 'checkout.session.async_payment_succeeded'):
            return 204
        payload = event['data']['object']
        order = self.find(payload.get('client_reference_id'))
        if not order or order['provider'] != 'stripe' or not order['provider_id'] or payload.get('id') != order['provider_id']:
            return 204
        stripe = self.providers['stripe']
        return 204 if self.paid(order, stripe.get(order['provider_id'])) else 409

def handler(app, operator_secret=''):
    if operator_secret and (len(operator_secret)<24 or not operator_secret.isascii()):
        raise ValueError('FT_REPORT_ACCESS deve essere un segreto ASCII di almeno 24 caratteri.')
    op_auth=('Bearer '+operator_secret).encode() if operator_secret else b''
    recovery_form = ('<form action="/recover" method="post"><label for="code">Codice di recupero</label> '
                     '<input id="code" name="code" required maxlength="43" autocomplete="off">'
                     '<button>Recupera il report</button></form>')

    status_form = ('<form action="/work/status" method="post"><label for="work-code">Codice della richiesta</label> '
                   '<input id="work-code" name="work_code" required maxlength="43" autocomplete="off">'
                   '<button>Controlla lo stato</button></form>')

    access_help = '<p><a href="/work/access">Come dare accesso senza condividere password</a></p>'

    def payment_buttons(field,value):
        buttons=''.join(f'<button name="provider" value="{method}">{method.title()} Sandbox</button> ' for method in app.providers)
        return (f'<form action="/start" method="post"><input type="hidden" name="{field}" value="{value}">{buttons}</form>'
                if buttons else '<p>Pagamento disattivato.</p>')

    def scope_text(s):
        if not s: return ''
        return '<dl>'+''.join('<dt>'+intake.LABELS[k]+'</dt><dd>'+html.escape(s[k])+'</dd>' for k in intake.FIELDS)+'</dl>'

    def form(old=None, offer='correzioni'):
        v=old or {}
        select=''.join(f'<option value="{k}"'+(' selected' if k==offer else '')+
                       f'>{label} · €{euros(cents)}'+(' dopo conferma' if k=='intervento' else '')+'</option>' for k,(cents,label) in OFFERS.items())
        inputs=''.join(f'<p><label for="{k}">{intake.LABELS[k]}</label><br>'
                       f'<input id="{k}" name="{k}" value="{html.escape(v.get(k,""))}" required maxlength="{intake.LIMITS[k]}"></p>'
                       for k in intake.FIELDS)
        return ('<form action="/review" method="post"><label for="offer">Offerta</label> '
                '<select id="offer" name="offer">'+select+'</select>'+inputs+
                '<button>Controlla il riepilogo</button></form><script defer src="/prefill.js"></script>')

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass  # Do not log retry tokens, references, or callback query strings.

        def reply(self, status, message='', location=None, auth=False, recover=None, script=False):
            body = ('<!doctype html><html lang="it"><meta charset="utf-8">'
                    '<meta name="viewport" content="width=device-width,initial-scale=1">'
                    '<title>FattiTrovareIA · ambiente di prova</title>'
                    '<h1>Pagamenti di prova</h1><p>Nessun addebito reale.</p>' + message).encode()
            if script: body=(Path(__file__).parent/'prefill.js').read_bytes()
            self.send_response(status)
            if location:
                self.send_header('Location', location)
            if recover:
                flags='; HttpOnly; SameSite=Lax; Path=/; Max-Age=2592000'
                if app.base.startswith('https://'): flags+='; Secure'
                self.send_header('Set-Cookie','ft_report='+recover+flags)
            if auth:
                self.send_header('WWW-Authenticate', 'Basic realm="FattiTrovareIA test", charset="UTF-8"')
            self.send_header('Content-Type', ('application/javascript' if script else 'text/html')+'; charset=utf-8')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Robots-Tag', 'noindex, nofollow')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Referrer-Policy', 'no-referrer')
            self.send_header('Content-Security-Policy', "default-src 'none'; script-src 'self'; form-action 'self' https://checkout.stripe.com https://www.sandbox.paypal.com; frame-ancestors 'none'; base-uri 'none'")
            self.send_header('Content-Length', str(len(body) if status != 204 else 0))
            self.end_headers()
            if status != 204:
                self.wfile.write(body)

        def allowed(self):
            if hmac.compare_digest(self.headers.get('Authorization','').encode('latin1'), app.auth):
                return True
            self.reply(401, '<p>Accesso riservato ai tester.</p>', auth=True)
            return False

        def read_body(self, limit):
            if self.headers.get('Transfer-Encoding'):
                raise ValueError()
            length = int(self.headers.get('Content-Length', '-1'))
            if not 0 <= length <= limit:
                raise ValueError()
            data = self.rfile.read(length)
            if len(data) != length:
                raise ValueError()
            return data

        def access_order(self):
            try:
                cookie=SimpleCookie(self.headers.get('Cookie',''))
                entry=cookie.get('ft_report')
                return app.report_status(entry.value) if entry else None
            except CookieError:
                return None

        def do_GET(self):
            p=urlsplit(self.path)
            q=parse_qs(p.query)
            if p.path in ('/operator/intake','/operator/work'):
                if not op_auth or not hmac.compare_digest(self.headers.get('Authorization','').encode('latin1'),op_auth):
                    return self.reply(404)
                if p.path=='/operator/work':
                    rows=app.pending_work()
                    return self.reply(200,'<h2>Richieste da valutare</h2>'+''.join(
                        '<p>Riferimento: <code>'+row['id']+'</code></p>'+scope_text(row) for row in rows)
                        if rows else '<p>Nessuna richiesta da valutare.</p>')
                o=app.scope(q.get('order',[''])[0])
                return self.reply(200,scope_text(o)) if o else self.reply(404)
            if not self.allowed(): return
            if p.path=='/prefill.js': return self.reply(200,script=True)
            if p.path=='/':
                note='' if app.providers else '<p>Checkout disattivato: nessun pagamento disponibile.</p>'
                return self.reply(200,note+form()+'<p><a href="/report">Riapri un report</a> · <a href="/work/status">Controlla una richiesta di intervento</a></p>')
            if p.path == '/work/access':
                return self.reply(200,
                    '<h2>Invito temporaneo al tuo sito</h2>'
                    '<ol><li>Concorda con noi la pagina e l’indirizzo professionale a cui inviare l’invito. '
                    'Dal pannello del tuo sito, invita quell’account: non condividere il tuo accesso.</li>'
                    '<li>Dai solo i permessi necessari per preparare la bozza. '
                    'Se non puoi limitarli e non vuoi dare accesso più ampio, lascia che pubblichi il tuo webmaster. '
                    'Non serve un account amministratore.</li>'
                    '<li>Concorda una finestra di massimo 48 ore. Attiva la scadenza se il sito la supporta; '
                    'altrimenti revoca tu l’accesso. Prima approvi la bozza, poi si pubblica; '
                    'revoca subito dopo il lavoro, anche se le 48 ore non sono passate.</li></ol>'
                    '<p>La password dell’account invitato viene impostata sul tuo sito tramite il suo invito, '
                    'se prevista. Qui non chiediamo password, link di invito o codici di accesso.</p>'
                    '<p><a href="/work/status">Controlla lo stato della richiesta</a></p>')
            if p.path == '/work/status':
                return self.reply(200,'<h2>Stato della richiesta di intervento</h2>'+status_form)
            if p.path == '/report':
                o=self.access_order()
                if not o:
                    return self.reply(200,'<h2>Riapri un report</h2>'+recovery_form)
                ref='<p>Riferimento ordine: <code>'+o['id']+'</code></p>'+scope_text(app.scope(o['id']))
                if o['state']!='paid':
                    resume=''
                    if o['provider']=='paypal' and 'paypal' in app.providers and o['provider_id']:
                        resume=('<form action="/paypal/confirm" method="post">'
                                f'<input type="hidden" name="order" value="{o["id"]}">'
                                f'<input type="hidden" name="token" value="{html.escape(o["provider_id"])}">'
                                '<button>Verifica il pagamento PayPal di prova</button></form>')
                    if o['provider']=='stripe' and 'stripe' in app.providers and o['provider_id']:
                        try:
                            if app.paid(o,app.providers['stripe'].get(o['provider_id'])):
                                return self.reply(303,location='/report')
                        except Upstream:
                            pass
                    return self.reply(200,'<h2>Pagamento di prova non ancora confermato</h2>'+ref+resume+recovery_form)
                if o['content'] is None:
                    return self.reply(200,'<h2>Report in preparazione</h2>'+ref+'<p><a href="/report">Aggiorna lo stato</a></p>'+recovery_form)
                return self.reply(200,'<h2>Report pronto</h2>'+ref+'<pre>'+html.escape(o['content'])+'</pre>'+recovery_form)
            if p.path == '/cancel':
                return self.reply(200, '<p>Procedura interrotta. Il ritorno non conferma alcun pagamento.</p><a href="/">Torna al test</a>')
            if p.path != '/return':
                return self.reply(404)
            oid = q.get('order', [''])[0]
            o = app.find(oid) if re.fullmatch(r'[0-9a-f]{32}', oid) else None
            recovered=self.access_order()
            if not recovered or recovered['id']!=oid:
                return self.reply(403,'<p>Recupera l’ordine con il codice privato.</p><a href="/report">Recupera il report</a>')
            if not o or not o['provider_id']:
                return self.reply(404)
            token = q.get('token' if o['provider']=='paypal' else 'session_id', [''])[0]
            if token != o['provider_id']:
                return self.reply(400, '<p>Riferimento non corrispondente.</p>')
            if o['state'] == 'paid':
                return self.reply(200, '<p>Pagamento di prova confermato dal gestore.</p><a href="/report">Vedi il report</a>')
            if o['provider'] == 'stripe':
                try:
                    if app.paid(o, app.providers['stripe'].get(o['provider_id'])):
                        return self.reply(200, '<p>Pagamento di prova confermato da Stripe.</p><a href="/report">Vedi il report</a>')
                except (KeyError, Upstream):
                    return self.reply(502, '<p>Verifica non disponibile; riprova più tardi.</p>')
                return self.reply(200, '<p>Pagamento non ancora confermato.</p>')
            return self.reply(200, '<p>Ritorno da PayPal; conferma la transazione di prova.</p>'
                                   '<form action="/paypal/confirm" method="post">'
                                   f'<input type="hidden" name="order" value="{html.escape(oid)}">'
                                   f'<input type="hidden" name="token" value="{html.escape(token)}">'
                                   '<button>Conferma PayPal Sandbox</button></form>')

        def do_POST(self):
            path = urlsplit(self.path).path
            try:
                if path == '/webhook/stripe':
                    if 'stripe' not in app.providers or not app.webhook:
                        return self.reply(404)
                    status = app.stripe_event(self.read_body(262144), self.headers.get('Stripe-Signature',''))
                    return self.reply(status)
                if path == '/operator/work':
                    supplied=self.headers.get('Authorization','').encode('latin1')
                    if not op_auth or not hmac.compare_digest(supplied,op_auth):
                        return self.reply(404)
                    if self.headers.get_content_type()!='application/json':
                        return self.reply(415)
                    obj=json.loads(self.read_body(1024))
                    if not isinstance(obj,dict) or not {'request','decision','publisher','scope_confirmed'} <= set(obj) <= {'request','decision','publisher','scope_confirmed','editor_confirmed'} or not all(isinstance(obj[k],str) for k in ('request','decision','publisher')):
                        return self.reply(400)
                    if obj['decision']=='approved' and obj['scope_confirmed'] is not True:
                        return self.reply(400, '<p>Conferma prima che la pagina si possa modificare e chi pubblicherà.</p>')
                    editor_confirmed=obj.get('editor_confirmed',False)
                    if type(editor_confirmed) is not bool:
                        return self.reply(400)
                    if obj['decision']=='approved' and obj['publisher']=='team' and not editor_confirmed:
                        return self.reply(400,'<p>Verifica l’invito nominativo e i permessi di modifica prima di approvare.</p>')
                    return self.reply(app.decide_work(obj['request'],obj['decision'],obj['publisher'],editor_confirmed))
                if path == '/operator/report':
                    supplied=self.headers.get('Authorization','').encode('latin1')
                    if not op_auth or not hmac.compare_digest(supplied,op_auth):
                        return self.reply(404)
                    if self.headers.get_content_type()!='application/json':
                        return self.reply(415)
                    obj=json.loads(self.read_body(20000))
                    if not isinstance(obj,dict) or set(obj)!={'order','report'} or not all(isinstance(v,str) for v in obj.values()):
                        return self.reply(400)
                    status=app.publish_report(obj['order'],obj['report'])
                    return self.reply(status, '<p>Report di prova salvato.</p>' if status==200 else '<p>Consegna non eseguita.</p>')
                if not self.allowed():
                    return
                if self.headers.get('Origin') != app.base:
                    return self.reply(403)
                if self.headers.get_content_type() != 'application/x-www-form-urlencoded':
                    return self.reply(415)
                f = {k:v[0] for k,v in parse_qs(self.read_body(4096).decode(), max_num_fields=6).items()}
                if path == '/recover':
                    code=f.get('code','').strip()
                    if not app.report_status(code):
                        return self.reply(404,'<p>Codice di recupero non valido.</p>'+recovery_form)
                    return self.reply(303,location='/report',recover=code)
                if path == '/review':
                    offer=f.get('offer','')
                    if offer not in OFFERS: return self.reply(400)
                    try: scope=intake.validated(f)
                    except (ValueError,TypeError):
                        return self.reply(400,'<p>Controlla che l’indirizzo sia pubblico e compila servizio e zona.</p>'+form(f,offer))
                    cents,label=OFFERS[offer]
                    ticket=intake.sign(app.review_key,offer,scope)
                    payment=(f'<form action="/work/request" method="post"><input type="hidden" name="review" value="{ticket}">'
                             '<p>Prima confermiamo che la pagina si può modificare e chi pubblicherà. Non inserire password.</p>'
                             '<button>Invia richiesta senza pagare</button></form>'
                             if offer=='intervento' else payment_buttons('review',ticket))
                    return self.reply(200,f'<h2>Stai chiedendo: {label} · €{euros(cents)}</h2>'+scope_text(scope)+payment+(access_help if offer=='intervento' else '')+'<details><summary>Modifica i dati</summary>'+form(scope,offer)+'</details>')
                if path == '/work/request':
                    offer,scope,ref=intake.checked(app.review_key,f.get('review',''))
                    if offer!='intervento':
                        return self.reply(400)
                    try: code=app.request_work(ref,scope)
                    except sqlite3.IntegrityError:
                        return self.reply(409,'<p>Richiesta già inviata. Usa il codice che hai salvato.</p>')
                    return self.reply(200,'<h2>Richiesta ricevuta, nessun addebito</h2>'
                                         f'<p>Salva questo codice privato: <code id="work-recovery">{code}</code></p>'
                                         '<p><a href="/work/status">Controlla lo stato</a></p>'+access_help)
                if path == '/work/status':
                    code=f.get('work_code','').strip()
                    case=app.work_status(code)
                    if not case:
                        return self.reply(404,'<p>Codice richiesta non valido.</p>'+status_form)
                    scope=scope_text(case)
                    if case['order_id']:
                        return self.reply(200,'<h2>Checkout già creato</h2>'+scope+'<p><a href="/report">Riapri il report con il codice ordine</a></p>')
                    if case['decision']=='pending':
                        return self.reply(200,'<h2>Richiesta in valutazione, nessun addebito</h2>'+scope+access_help+status_form)
                    if case['decision']=='declined':
                        return self.reply(200,'<h2>Intervento non approvato, nessun addebito</h2>'+scope)
                    if not work.current(case):
                        return self.reply(200,'<h2>Conferma non più valida, nessun addebito</h2>'+scope+
                                             '<p><a href="/">Invia una nuova richiesta</a></p>')
                    return self.reply(200,'<h2>Intervento approvato · €149.00</h2>'+scope+
                                      '<p>Pubblica: '+html.escape(work.PUBLISHERS[case['publisher']])+'</p>'+
                                      (access_help if case['publisher']=='team' else '')+
                                      payment_buttons('work_code',code))
                if path == '/start':
                    provider=f.get('provider')
                    if provider not in app.providers:
                        return self.reply(400, '<p>Metodo di prova non disponibile.</p>')
                    work_code=f.get('work_code','')
                    if work_code and not f.get('review'):
                        offer,scope,review_id='intervento',{},''
                    elif not work_code:
                        offer,scope,review_id=intake.checked(app.review_key,f.get('review',''))
                        if offer!='correzioni':
                            return self.reply(409,'<p>Prima serve una richiesta approvata.</p>')
                    else:
                        return self.reply(400)
                    try: url,oid,code=app.create(provider,offer,scope,review_id,work_code)
                    except NotApproved:
                        return self.reply(409,'<p>Prima serve una richiesta approvata.</p>')
                    except sqlite3.IntegrityError:
                        return self.reply(409,'<p>Riepilogo già utilizzato. Riapri il report prima di creare un altro ordine.</p><a href="/report">Riapri il report</a>')
                    return self.reply(200, '<h2>Salva il codice prima di continuare</h2>'
                                      '<p>Con questo codice puoi recuperare il report anche se chiudi la pagina.</p>'
                                      f'<p><code id="recovery-code">{code}</code></p><p>Non condividerlo.</p>'
                                      f'<p><a href="{html.escape(url)}" rel="noreferrer">Continua al pagamento di prova</a></p>',
                                      recover=code)
                if path == '/paypal/confirm' and 'paypal' in app.providers:
                    o = app.find(f.get('order',''))
                    access=self.access_order()
                    if not access or not o or access['id']!=o['id'] or o['provider'] != 'paypal' or not o['provider_id'] or f.get('token') != o['provider_id']:
                        return self.reply(400)
                    if o['state'] == 'paid' or app.paid(o, app.providers['paypal'].complete(o)):
                        return self.reply(200, '<p>Pagamento di prova confermato da PayPal.</p><a href="/report">Vedi il report</a>')
                    return self.reply(409, '<p>PayPal non ha confermato la transazione.</p>')
                return self.reply(404)
            except (ValueError, KeyError, TypeError):
                return self.reply(400)
            except Upstream:
                return self.reply(502, '<p>Gestore non disponibile; nessun esito confermato.</p>')
    return Handler

def sandbox_gate(env):
    # Credentials alone can never enable payment controls.
    if env.get('FT_ENABLE_SANDBOX') != '1':
        return None, None, ''
    key = env.get('STRIPE_TEST_SECRET','')
    w = env.get('STRIPE_TEST_WEBHOOK','')
    client = env.get('PAYPAL_SANDBOX_CLIENT','')
    secret = env.get('PAYPAL_SANDBOX_SECRET','')
    return Stripe(key) if key else None, PayPal(client,secret) if client or secret else None, w

def main():
    stripe, paypal, webhook = sandbox_gate(os.environ)
    app = App(os.environ.get('FT_DB','sandbox.db'), os.environ.get('FT_ORIGIN','http://127.0.0.1:8098'),
              os.environ['FT_ACCESS'], stripe, paypal, webhook)
    ThreadingHTTPServer((os.environ.get('FT_BIND','127.0.0.1'), 8098), handler(app,os.environ.get('FT_REPORT_ACCESS',''))).serve_forever()

if __name__ == '__main__':
    main()
