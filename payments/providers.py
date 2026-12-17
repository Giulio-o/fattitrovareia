"""Hosted checkout adapters. This module has no production mode."""
import base64
import hashlib
import hmac
import json
import re
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

STRIPE = 'https://api.stripe.com'
PAYPAL = 'https://api-m.sandbox.paypal.com'

class Upstream(Exception):
    pass

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None

def request(url, method='GET', headers=None, data=None):
    try:
        req = Request(url, method=method, headers=headers or {}, data=data)
        with build_opener(NoRedirect()).open(req, timeout=12) as res:
            obj = json.loads(res.read(512_001))
            if not isinstance(obj, dict):
                raise ValueError()
            return obj
    except (HTTPError, URLError, OSError, ValueError) as exc:
        raise Upstream('Risposta del gestore non disponibile; nessun esito confermato.') from exc

def id_ok(provider, value):
    if not isinstance(value, str):
        return False
    pattern = r'cs_test_[a-zA-Z0-9_]+' if provider == 'stripe' else r'[A-Z0-9]{8,50}'
    return re.fullmatch(pattern, value) is not None

def hosted_url(url, host):
    p = urlsplit(url)
    if p.scheme != 'https' or p.netloc != host or not p.path:
        raise Upstream('Indirizzo di checkout non riconosciuto.')
    return url

def signed_stripe(raw, header, secret, now=None):
    if not secret or not header:
        return False
    parts = [x.strip().split('=', 1) for x in header.split(',')]
    stamps = [v for k, v in (x for x in parts if len(x) == 2) if k == 't']
    digests = [v for k, v in (x for x in parts if len(x) == 2) if k == 'v1']
    if len(stamps) != 1 or not re.fullmatch(r'[0-9]{1,14}', stamps[0]):
        return False
    if abs((time.time() if now is None else now) - int(stamps[0])) > 300:
        return False
    expected = hmac.new(secret.encode(), stamps[0].encode() + b'.' + raw, hashlib.sha256).hexdigest()
    return any(re.fullmatch(r'[0-9a-f]{64}', d) and hmac.compare_digest(expected, d) for d in digests)

def verified_stripe(obj, order):
    return (obj.get('id') == order['provider_id'] and obj.get('livemode') is False
            and obj.get('mode') == 'payment' and obj.get('status') == 'complete'
            and obj.get('payment_status') == 'paid' and obj.get('currency') == 'eur'
            and obj.get('amount_total') == order['amount']
            and obj.get('client_reference_id') == order['id'])

def euros(cents):
    return f'{cents // 100}.{cents % 100:02d}'

def verified_paypal(obj, order):
    if obj.get('id') != order['provider_id'] or obj.get('status') != 'COMPLETED':
        return False
    units = obj.get('purchase_units') or []
    if len(units) != 1 or units[0].get('reference_id') != order['id']:
        return False
    captures = (units[0].get('payments') or {}).get('captures') or []
    return (len(captures) == 1 and captures[0].get('status') == 'COMPLETED'
            and bool(captures[0].get('id')) and captures[0].get('amount') ==
            {'currency_code': 'EUR', 'value': euros(order['amount'])})

class Stripe:
    def __init__(self, secret, http=request):
        if not secret.startswith('sk_test_'):
            raise ValueError('Configurare esclusivamente una chiave Stripe di test.')
        self.headers = {'Authorization': 'Bearer ' + secret}
        self.http = http

    def create(self, order, base):
        oid = order['id']
        fields = {'mode': 'payment', 'payment_method_types[0]': 'card',
                  'client_reference_id': oid,
                  'success_url': base + '/return?order=' + oid + '&session_id={CHECKOUT_SESSION_ID}',
                  'cancel_url': base + '/cancel?order=' + oid,
                  'line_items[0][price_data][currency]': 'eur',
                  'line_items[0][price_data][unit_amount]': order['amount'],
                  'line_items[0][price_data][product_data][name]': order['label'],
                  'line_items[0][quantity]': 1}
        obj = self.http(STRIPE + '/v1/checkout/sessions', 'POST',
                        {**self.headers, 'Content-Type': 'application/x-www-form-urlencoded',
                         'Idempotency-Key': oid}, urlencode(fields).encode())
        oid_provider = obj.get('id')
        if not id_ok('stripe', oid_provider) or obj.get('livemode') is not False:
            raise Upstream('Stripe non ha restituito una sessione di test.')
        return oid_provider, hosted_url(obj.get('url', ''), 'checkout.stripe.com')

    def get(self, oid):
        if not id_ok('stripe', oid):
            raise Upstream('Sessione non valida.')
        return self.http(STRIPE + '/v1/checkout/sessions/' + oid, headers=self.headers)

class PayPal:
    def __init__(self, client, secret, http=request):
        if not client or not secret:
            raise ValueError('Configurare credenziali PayPal Sandbox.')
        self.basic = 'Basic ' + base64.b64encode((client + ':' + secret).encode()).decode()
        self.http = http

    def token(self):
        obj = self.http(PAYPAL + '/v1/oauth2/token', 'POST',
                        {'Authorization': self.basic, 'Content-Type': 'application/x-www-form-urlencoded'},
                        b'grant_type=client_credentials')
        if not obj.get('access_token'):
            raise Upstream('Token PayPal Sandbox non disponibile.')
        return obj['access_token']

    def order_request(self, path, method='GET', payload=None, key=None):
        headers = {'Authorization': 'Bearer ' + self.token(), 'Accept': 'application/json'}
        if payload is not None:
            headers.update({'Content-Type': 'application/json', 'Prefer': 'return=representation'})
        if key:
            headers['PayPal-Request-Id'] = key
        return self.http(PAYPAL + '/v2/checkout/orders' + path, method, headers,
                         json.dumps(payload).encode() if payload is not None else None)

    def create(self, order, base):
        oid = order['id']
        obj = self.order_request('', 'POST', {'intent': 'CAPTURE',
              'purchase_units': [{'reference_id': oid, 'description': order['label'],
                                  'amount': {'currency_code': 'EUR', 'value': euros(order['amount'])}}],
              'payment_source': {'paypal': {'experience_context': {
                  'return_url': base + '/return?order=' + oid,
                  'cancel_url': base + '/cancel?order=' + oid,
                  'shipping_preference': 'NO_SHIPPING', 'user_action': 'PAY_NOW'}}}}, oid)
        url = next((x.get('href', '') for x in obj.get('links', [])
                    if x.get('rel') in ('payer-action', 'approve')), '')
        if not id_ok('paypal', obj.get('id')):
            raise Upstream('Ordine PayPal Sandbox non valido.')
        return obj['id'], hosted_url(url, 'www.sandbox.paypal.com')

    def complete(self, order):
        oid = order['provider_id']
        if not id_ok('paypal', oid):
            raise Upstream('Ordine non valido.')
        path = '/' + oid
        obj = self.order_request(path)
        # Repeated returns do not capture twice. The capture key is stable.
        if obj.get('status') == 'APPROVED' and obj.get('id') == oid:
            units = obj.get('purchase_units') or []
            if len(units) != 1 or units[0].get('reference_id') != order['id'] or units[0].get('amount') != {
                    'currency_code': 'EUR', 'value': euros(order['amount'])}:
                raise Upstream('Importo o riferimento PayPal non corrispondente.')
            obj = self.order_request(path + '/capture', 'POST', {}, 'cap-' + order['id'])
            if obj.get('status') == 'COMPLETED' and not verified_paypal(obj, order):
                obj = self.order_request(path)
        return obj
