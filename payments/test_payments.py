import base64
from concurrent.futures import ThreadPoolExecutor
import re
import hashlib
import hmac
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
from threading import Thread
import time
import unittest
from urllib.parse import parse_qs, urlencode

from providers import PayPal, Stripe, Upstream, signed_stripe, verified_paypal
from server import App, handler, sandbox_gate

class StripeMock:
    def __init__(self):
        self.offer = None
        self.result = {}
    def __call__(self,url,method='GET',headers=None,data=None):
        if method=='POST':
            self.offer=parse_qs(data.decode())
            return {'id':'cs_test_demo1','url':'https://checkout.stripe.com/c/pay/cs_test_demo1','livemode':False}
        assert url.endswith('/cs_test_demo1')
        return self.result

class PayPalMock:
    def __init__(self):
        self.amount=None
        self.ref=None
        self.capture_keys=[]
        self.approved=False
    def __call__(self,url,method='GET',headers=None,data=None):
        assert url.startswith('https://api-m.sandbox.paypal.com/')
        if url.endswith('/v1/oauth2/token'):
            assert data==b'grant_type=client_credentials'
            return {'access_token':'simulated-token'}
        if url.endswith('/orders'):
            purchase=json.loads(data)['purchase_units'][0]
            self.ref, self.amount=purchase['reference_id'],purchase['amount']
            return {'id':'SANDBOX123','links':[{'rel':'payer-action','href':'https://www.sandbox.paypal.com/checkoutnow?token=SANDBOX123'}]}
        if method=='GET':
            return {'id':'SANDBOX123','status':'APPROVED' if self.approved else 'CREATED',
                    'purchase_units':[{'reference_id':self.ref, 'amount':self.amount}]}
        assert url.endswith('/capture')
        self.capture_keys.append(headers['PayPal-Request-Id'])
        return {'id':'SANDBOX123','status':'COMPLETED','purchase_units':[{'reference_id':self.ref,
                'payments':{'captures':[{'id':'TESTCAP','status':'COMPLETED','amount':self.amount}]}}]}

class Checks(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.s,self.p=StripeMock(),PayPalMock()
        self.auth='Basic '+base64.b64encode(b'pilot:local-testing-access-123').decode()
        self.a=App(str(Path(self.tmp.name)/'test.db'),'http://127.0.0.1:8098','local-testing-access-123',
                   Stripe('sk_test_fake',self.s),PayPal('fake','fake',self.p),'whsec_fake')
        self.cookie=None
        self.http=ThreadingHTTPServer(('127.0.0.1',0),handler(self.a,'operator-secret-for-tests-123'))
        self.thread=Thread(target=self.http.serve_forever,daemon=True)
        self.thread.start()

    def tearDown(self):
        self.http.shutdown()
        self.http.server_close()
        self.thread.join()
        self.tmp.cleanup()

    def req(self, method, path, body=None, auth=True, origin=True, extras=None):
        c=HTTPConnection('127.0.0.1',self.http.server_port,timeout=4)
        h={}
        if auth: h['Authorization']=self.auth
        if origin: h['Origin']=self.a.base
        if self.cookie: h['Cookie']=self.cookie
        if body is not None: h['Content-Type']='application/x-www-form-urlencoded'
        h.update(extras or {})
        c.request(method,path,body,h)
        r=c.getresponse()
        cookie=r.getheader('Set-Cookie')
        if cookie: self.cookie=cookie.split(';',1)[0]
        res=r.status, r.getheader('Location'),r.read().decode()
        c.close()
        return res

    def review(self, offer='correzioni', **overrides):
        fields={'page':'https://esempio.it/servizi','service':'Cessione quote','area':'Agliana','offer':offer}
        status,_,page=self.req('POST','/review',urlencode({**fields,**overrides}))
        self.assertEqual(status,200)
        return re.search(r'name="review" value="([^"]+)',page)[1],page

    def start(self, provider='stripe',offer='correzioni'):
        ticket,_=self.review(offer)
        return self.req('POST','/start',urlencode({'provider':provider,'review':ticket,'amount':1}))

    def new_stripe(self):
        status,_,page=self.start()
        self.assertEqual(status,200)
        self.assertIn('https://checkout.stripe.com/',page)
        self.code=re.search(r'<code id="recovery-code">([^<]+)',page)[1]
        oid=self.s.offer['client_reference_id'][0]
        self.assertEqual(self.s.offer['line_items[0][price_data][unit_amount]'],['2990'])
        self.s.result={'id':'cs_test_demo1','livemode':False,'mode':'payment','status':'complete',
                       'payment_status':'paid','currency':'eur','amount_total':2990,'client_reference_id':oid}
        return oid

    def test_gate_and_amount(self):
        self.assertEqual(self.req('GET','/',auth=False)[0],401)
        self.assertEqual(self.req('POST','/start','provider=stripe&offer=correzioni',origin=False)[0],403)
        self.assertEqual(self.req('POST','/start','provider=stripe&offer=other')[0],400)
        self.new_stripe()

    def test_stripe_redirect_is_not_payment(self):
        oid=self.new_stripe()
        self.s.result['payment_status']='unpaid'
        path='/return?order='+oid+'&session_id=cs_test_demo1'
        self.assertIn('non ancora confermato',self.req('GET',path)[2])
        self.assertEqual(self.req('GET',path+'x')[0],400)
        self.s.result.update(payment_status='paid',amount_total=20)
        self.assertIn('non ancora confermato',self.req('GET',path)[2])
        self.assertEqual(self.a.find(oid)['state'],'pending')
        self.s.result['amount_total']=2990
        self.assertIn('confermato da Stripe',self.req('GET',path)[2])

    def test_stripe_webhook_replay_and_bad_signature(self):
        oid=self.new_stripe()
        raw=json.dumps({'livemode':False,'type':'checkout.session.completed',
                        'data':{'object':self.s.result}}).encode()
        now=int(time.time())
        sig=hmac.new(b'whsec_fake',str(now).encode()+b'.'+raw,hashlib.sha256).hexdigest()
        hdr={'Stripe-Signature':f't={now},v1={sig}'}
        self.assertEqual(self.req('POST','/webhook/stripe',raw+b' ',auth=False,extras=hdr)[0],400)
        self.assertFalse(signed_stripe(raw,hdr['Stripe-Signature'],'whsec_fake',now+301))
        for _ in range(2):
            self.assertEqual(self.req('POST','/webhook/stripe',raw,auth=False,extras=hdr)[0],204)
        self.assertEqual(self.a.find(oid)['state'],'paid')

    def test_paypal_get_does_not_capture_completed_once(self):
        self.assertEqual(self.start('paypal','intervento')[0],200)
        self.assertEqual(self.p.amount,{'currency_code':'EUR','value':'149.00'})
        oid=self.p.ref
        path='/return?order='+oid+'&token=SANDBOX123'
        self.assertIn('Conferma PayPal Sandbox',self.req('GET',path)[2])
        f='order='+oid+'&token=SANDBOX123'
        self.assertEqual(self.req('POST','/paypal/confirm',f+'bad')[0],400)
        self.assertEqual(self.req('POST','/paypal/confirm',f)[0],409)
        self.assertEqual(self.p.capture_keys,[])
        self.p.approved=True
        for _ in range(2):
            self.assertEqual(self.req('POST','/paypal/confirm',f)[0],200)
        self.assertEqual(self.a.find(oid)['state'],'paid')
        self.assertEqual(self.p.capture_keys,['cap-'+oid])

    def test_paypal_mismatch_refused_before_capture(self):
        self.start('paypal')
        oid=self.p.ref
        self.p.approved=True
        self.p.amount['value']='29.91'
        self.assertEqual(self.req('POST','/paypal/confirm','order='+oid+'&token=SANDBOX123')[0],502)
        self.assertEqual(self.p.capture_keys,[])
        self.assertFalse(verified_paypal({'id':'SANDBOX123','status':'APPROVED'},self.a.find(oid)))

    def test_default_does_not_enable_checkout_even_with_keys(self):
        self.assertEqual(sandbox_gate({'STRIPE_TEST_SECRET':'sk_test_fake','PAYPAL_SANDBOX_CLIENT':'fake',
                                       'PAYPAL_SANDBOX_SECRET':'fake'}),(None,None,''))

    def test_entire_report_flow_recovers_after_browser_close(self):
        oid=self.new_stripe()
        operator={'Authorization':'Bearer operator-secret-for-tests-123','Content-Type':'application/json'}
        report=json.dumps({'order':oid,'report':'Suggerimento <prova>: chiarire il titolo.'})
        self.assertEqual(self.req('POST','/operator/report',report)[0],404)
        self.assertEqual(self.req('POST','/operator/report',report,extras=operator)[0],409)
        # Simulate closing the browser: no checkout return and no cookie.
        self.cookie=None
        self.assertIn('Codice di recupero',self.req('GET','/report')[2])
        self.assertEqual(self.req('GET','/return?order='+oid+'&session_id=cs_test_demo1')[0],403)
        self.assertEqual(self.req('POST','/recover','code='+oid)[0],404)
        self.assertEqual(self.req('POST','/recover','code='+self.code)[0],303)
        # An authorized status check independently reads the sandbox provider.
        self.assertEqual(self.req('GET','/report')[0],303)
        self.assertIn('Report in preparazione',self.req('GET','/report')[2])
        for _ in range(2):
            self.assertEqual(self.req('POST','/operator/report',report,extras=operator)[0],200)
        other=json.dumps({'order':oid,'report':'Non sovrascrivere'})
        self.assertEqual(self.req('POST','/operator/report',other,extras=operator)[0],409)
        page=self.req('GET','/report')[2]
        self.assertIn('Report pronto',page)
        self.assertIn('Suggerimento &lt;prova&gt;',page)
        self.cookie=None
        self.assertNotIn('Suggerimento',self.req('GET','/report')[2])
        self.assertEqual(self.req('POST','/recover','code='+self.code)[0],303)
        self.assertIn('Report pronto',self.req('GET','/report')[2])

    def test_parallel_payment_confirmations_create_one_report(self):
        oid=self.new_stripe()
        order=self.a.find(oid)
        with ThreadPoolExecutor(4) as pool:
            self.assertTrue(all(pool.map(lambda _:self.a.paid(order,self.s.result),range(8))))
        with self.a.db() as cx:
            self.assertEqual(cx.execute('SELECT count(*) FROM reports WHERE order_id=?',(oid,)).fetchone()[0],1)

    def test_paypal_report_starts_only_after_completed_capture(self):
        self.start('paypal')
        oid=self.p.ref
        f='order='+oid+'&token=SANDBOX123'
        self.assertIn('non ancora confermato',self.req('GET','/report')[2])
        self.p.approved=True
        self.assertEqual(self.req('POST','/paypal/confirm',f)[0],200)
        self.assertIn('Report in preparazione',self.req('GET','/report')[2])

    def test_review_can_be_edited_and_scope_stays_with_order(self):
        ticket,page=self.review('intervento',service='Bilancio e fiscalità',area='Prato')
        self.assertIn('Bilancio e fiscalità',page)
        self.assertIn('€149.00',page)
        self.assertIn('Modifica i dati',page)
        first=self.req('POST','/start',urlencode({'provider':'stripe','review':ticket,'area':'cambiata'}))
        self.assertEqual(first[0],200)
        oid=self.s.offer['client_reference_id'][0]
        self.assertEqual(dict(self.a.scope(oid)),{'page':'https://esempio.it/servizi','service':'Bilancio e fiscalità','area':'Prato'})
        self.assertNotIn('Bilancio',str(self.s.offer))
        self.assertEqual(self.req('POST','/start',urlencode({'provider':'stripe','review':ticket}))[0],409)
        self.assertEqual(self.req('GET','/operator/intake?order='+oid)[0],404)
        op={'Authorization':'Bearer operator-secret-for-tests-123'}
        self.assertIn('Bilancio e fiscalità',self.req('GET','/operator/intake?order='+oid,extras=op)[2])

    def test_missing_private_or_tampered_scope_rejected(self):
        for url in ('','https://esempio.it/?token=privato','http://127.0.0.1/'):
            f=urlencode({'offer':'correzioni','page':url,'service':'A','area':'B'})
            self.assertEqual(self.req('POST','/review',f)[0],400)
        ticket,page=self.review()
        changed=('A' if not ticket.startswith('A') else 'B')+ticket[1:]
        self.assertEqual(self.req('POST','/start',urlencode({'provider':'stripe','review':changed}))[0],400)
        self.assertIsNone(self.s.offer)

    def test_live_rejected(self):
        with self.assertRaises(ValueError):
            Stripe('sk_live_no')
        with self.assertRaises(Upstream):
            from providers import hosted_url
            hosted_url('https://www.paypal.com/checkoutnow','www.sandbox.paypal.com')

if __name__=='__main__':
    unittest.main()
