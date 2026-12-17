from email.message import Message
from http.client import HTTPConnection
from threading import Thread
import json
import unittest

from audit import ScanError, diagnose, page_url, public_ipv4, request_headers
from server import Server, handler

GOOD='<html><head><title>Consulenza per imprese</title></head><body><h1>Fiscalità delle Srl</h1></body></html>'
URL='https://esempio.it/servizi'

def fixture(url):
    return url,Message(),GOOD.replace('<title>Consulenza per imprese</title>','<title>Home</title>'),200

class AuditTests(unittest.TestCase):
    def test_standard_https_authority_omits_default_port(self):
        self.assertEqual(request_headers('esempio.it')['Host'],'esempio.it')
    def test_normalizes_and_limits_input(self):
        self.assertEqual(page_url('Esempio.it/servizi'),URL)
        for value in (None,'file:///page','https://esempio.it:8443/','https://esempio.it/?ref=10',
                      'https://localhost/','https://127.0.0.1/','https://[::1]/','https://user@esempio.it/'):
            with self.subTest(value=value), self.assertRaises(ScanError): page_url(value)
    def test_resolution_filters_non_public(self):
        rows=lambda ip:(0,0,0,'',(ip,443))
        self.assertEqual(public_ipv4('esempio.it',443,lambda *a,**k:[rows('1.1.1.1')]),'1.1.1.1')
        for address in ('127.0.0.1','10.0.0.1','100.64.0.1','169.254.0.1','224.0.0.1','::ffff:1.1.1.1'):
            with self.subTest(address=address), self.assertRaises(ScanError):
                public_ipv4('esempio.it',443,lambda *a,**k:[rows('1.1.1.1'),rows(address)])
    def test_no_result_not_an_error(self):
        self.assertEqual(diagnose(URL,Message(),GOOD,200),{'url':URL,'status':'checked','finding':None})
    def test_only_one_high_priority_finding(self):
        h=Message()
        h['X-Robots-Tag']='Googlebot: noindex'
        r=diagnose(URL,h,'<head><title>Home</title></head><body></body>',200)
        self.assertEqual(r['finding']['title'],'La pagina chiede di non essere indicizzata')
    def test_intermediate_or_denied_is_not_diagnosis(self):
        for status in (401,403,404,429,503):
            with self.subTest(status=status):
                self.assertEqual(diagnose(URL,Message(),'',status)['status'],'unverified')
    def test_canonical_evidence(self):
        html=GOOD.replace('</head>','<link rel="canonical" href="https://altro.it/a"></head>')
        self.assertEqual(diagnose(URL,Message(),html,200)['finding']['title'],
                         'La pagina indica come principale un altro dominio')
    def test_http_form_and_response(self):
        origin='http://127.0.0.1:8099'
        with Server(('127.0.0.1',0),handler(origin,fixture)) as web:
            t=Thread(target=web.serve_forever,daemon=True);t.start()
            try:
                c=HTTPConnection('127.0.0.1',web.server_port,timeout=4)
                c.request('GET','/')
                r=c.getresponse(); self.assertIn('Controlla gratis',r.read().decode()); c.close()
                for headers,status in (({},403),({'Origin':origin,'Content-Type':'application/json'},200)):
                    c=HTTPConnection('127.0.0.1',web.server_port,timeout=4)
                    c.request('POST','/check',json.dumps({'url':URL}),headers)
                    r=c.getresponse();data=json.loads(r.read());self.assertEqual(r.status,status);c.close()
                    if status==200: self.assertEqual(data['finding']['title'],'Il titolo della pagina è generico')
            finally:
                web.shutdown(); t.join()

if __name__=='__main__': unittest.main()
