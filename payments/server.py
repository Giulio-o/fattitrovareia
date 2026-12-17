"""Private FattiTrovareIA checkout pilot. Sandbox only."""
import base64
import hmac
import html
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import re
import secrets
import sqlite3
from contextlib import contextmanager
from urllib.parse import parse_qs, urlsplit

from providers import PayPal, Stripe, Upstream, euros, signed_stripe, verified_paypal, verified_stripe

OFFERS = {'correzioni': (2990, 'Correzioni scritte'),
          'intervento': (14900, 'Una pagina e nuovo test')}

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
        self.auth = b'Basic ' + base64.b64encode(('pilot:' + access).encode())
        self.providers = {k:v for k,v in [('stripe', stripe), ('paypal', paypal)] if v}
        with self.db() as cx:
            cx.execute('''CREATE TABLE IF NOT EXISTS orders
                          (id TEXT PRIMARY KEY, provider TEXT NOT NULL, provider_id TEXT,
                           offer TEXT NOT NULL, amount INTEGER NOT NULL,
                           state TEXT NOT NULL DEFAULT 'pending',
                           UNIQUE(provider, provider_id))''')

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

    def create(self, provider, offer):
        oid = secrets.token_hex(16)
        amount, label = OFFERS[offer]
        with self.db() as cx:
            cx.execute('INSERT INTO orders (id,provider,offer,amount) VALUES (?,?,?,?)',
                       (oid, provider, offer, amount))
        pid, url = self.providers[provider].create({'id': oid, 'amount': amount, 'label': label}, self.base)
        with self.db() as cx:
            cx.execute('UPDATE orders SET provider_id=? WHERE id=?', (pid, oid))
        return url

    def paid(self, order, obj):
        checker = verified_stripe if order['provider'] == 'stripe' else verified_paypal
        if not checker(obj, order):
            return False
        with self.db() as cx:
            cx.execute("UPDATE orders SET state='paid' WHERE id=? AND state='pending'", (order['id'],))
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

def handler(app):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass  # Do not log retry tokens, references, or callback query strings.

        def reply(self, status, message='', location=None, auth=False):
            body = ('<!doctype html><html lang="it"><meta charset="utf-8">'
                    '<meta name="viewport" content="width=device-width,initial-scale=1">'
                    '<title>FattiTrovareIA · ambiente di prova</title>'
                    '<h1>Pagamenti di prova</h1><p>Nessun addebito reale.</p>' + message).encode()
            self.send_response(status)
            if location:
                self.send_header('Location', location)
            if auth:
                self.send_header('WWW-Authenticate', 'Basic realm="FattiTrovareIA test", charset="UTF-8"')
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Robots-Tag', 'noindex, nofollow')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Referrer-Policy', 'no-referrer')
            self.send_header('Content-Security-Policy', "default-src 'none'; form-action 'self' https://checkout.stripe.com https://www.sandbox.paypal.com; frame-ancestors 'none'; base-uri 'none'")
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

        def do_GET(self):
            if not self.allowed():
                return
            p = urlsplit(self.path)
            q = parse_qs(p.query)
            if p.path == '/':
                cards=[]
                for name,(cents,label) in OFFERS.items():
                    buttons = ''.join(f'<button name="provider" value="{method}">{method.title()} Sandbox</button> '
                                      for method in app.providers)
                    cards.append(f'<h2>{label} · €{euros(cents)}</h2><form action="/start" method="post">'
                                 f'<input type="hidden" name="offer" value="{name}">{buttons}</form>')
                note = '' if app.providers else '<p>Checkout disattivato: nessun pagamento disponibile.</p>'
                return self.reply(200, note + ''.join(cards))
            if p.path == '/cancel':
                return self.reply(200, '<p>Procedura interrotta. Il ritorno non conferma alcun pagamento.</p><a href="/">Torna al test</a>')
            if p.path != '/return':
                return self.reply(404)
            oid = q.get('order', [''])[0]
            o = app.find(oid) if re.fullmatch(r'[0-9a-f]{32}', oid) else None
            if not o or not o['provider_id']:
                return self.reply(404)
            token = q.get('token' if o['provider']=='paypal' else 'session_id', [''])[0]
            if token != o['provider_id']:
                return self.reply(400, '<p>Riferimento non corrispondente.</p>')
            if o['state'] == 'paid':
                return self.reply(200, '<p>Pagamento di prova confermato dal gestore.</p>')
            if o['provider'] == 'stripe':
                try:
                    if app.paid(o, app.providers['stripe'].get(o['provider_id'])):
                        return self.reply(200, '<p>Pagamento di prova confermato da Stripe.</p>')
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
                if not self.allowed():
                    return
                if self.headers.get('Origin') != app.base:
                    return self.reply(403)
                if self.headers.get_content_type() != 'application/x-www-form-urlencoded':
                    return self.reply(415)
                f = {k:v[0] for k,v in parse_qs(self.read_body(4096).decode(), max_num_fields=4).items()}
                if path == '/start':
                    offer, provider = f.get('offer'), f.get('provider')
                    if offer not in OFFERS or provider not in app.providers:
                        return self.reply(400, '<p>Offerta o metodo di prova non disponibile.</p>')
                    return self.reply(303, location=app.create(provider, offer))
                if path == '/paypal/confirm' and 'paypal' in app.providers:
                    o = app.find(f.get('order',''))
                    if not o or o['provider'] != 'paypal' or not o['provider_id'] or f.get('token') != o['provider_id']:
                        return self.reply(400)
                    if o['state'] == 'paid' or app.paid(o, app.providers['paypal'].complete(o)):
                        return self.reply(200, '<p>Pagamento di prova confermato da PayPal.</p>')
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
    ThreadingHTTPServer((os.environ.get('FT_BIND','127.0.0.1'), 8098), handler(app)).serve_forever()

if __name__ == '__main__':
    main()
