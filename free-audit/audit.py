"""One public HTML page, no credentials, no script execution, no crawl."""
import http.client
import ipaddress
import re
import socket
import ssl
import threading
import time
from html.parser import HTMLParser
from urllib.parse import quote, urljoin, urlsplit, urlunsplit

MAX_BODY = 350_000
TIME_BUDGET = 8
TLS = ssl.create_default_context()

class ScanError(Exception):
    pass

def page_url(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 500:
        raise ScanError('Inserisci l’indirizzo di una pagina pubblica.')
    s=value.strip()
    if not s or re.search(r'[\s\x00-\x1f\x7f\\]',s):
        raise ScanError('Indirizzo non valido.')
    if '://' not in s:
        s='https://'+s
    try:
        p=urlsplit(s)
        host=(p.hostname or '').encode('idna').decode('ascii').lower().rstrip('.')
        port=p.port
    except (ValueError,UnicodeError):
        raise ScanError('Indirizzo non valido.') from None
    if (p.scheme not in ('http','https') or not host or p.username is not None
        or p.password is not None or p.query or p.fragment or '%' in p.netloc
        or (port is not None and port != (443 if p.scheme=='https' else 80))
        or not re.fullmatch(r'(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{1,62}',host)
        or host.endswith(('.local','.internal','.localhost','.test','.example','.invalid','.onion','.lan','.home','.arpa'))):
        raise ScanError('Usa un normale indirizzo pubblico, senza credenziali, parametri o porte alternative.')
    return urlunsplit((p.scheme,host,quote(p.path or '/',safe="/%:@!$&'()*+,;=-._~"),'',''))

def public_ipv4(host, port, resolver=socket.getaddrinfo):
    entries=resolver(host,port,type=socket.SOCK_STREAM)
    ips=[ipaddress.ip_address(e[4][0]) for e in entries]
    if not ips or any(not a.is_global or a.is_multicast or a.is_reserved or
                      (a.version==6 and (a.ipv4_mapped or a.sixtofour or a.teredo or a.is_site_local)) for a in ips):
        raise ScanError('Questo indirizzo non è disponibile per il controllo pubblico.')
    ipv4=next((str(a) for a in ips if a.version==4),None)
    if not ipv4:
        raise ScanError('Questo sito non è ancora supportato dal controllo.')
    return ipv4

def remaining(end):
    left=end-time.monotonic()
    if left<=0:
        raise ScanError('Il sito ha impiegato troppo tempo a rispondere.')
    return left

def request_headers(host):
    return {'Host':host,'Accept':'text/html','Accept-Encoding':'identity',
            'User-Agent':'FattiTrovareIA/1.0 Public page check','Connection':'close'}

def fetch(url, deadline=None):
    url=page_url(url)
    end=deadline or time.monotonic()+TIME_BUDGET
    for hop in range(3):
        p=urlsplit(url)
        port=443 if p.scheme=='https' else 80
        ip=public_ipv4(p.hostname,port)
        timeout=min(remaining(end),4)
        conn=http.client.HTTPConnection(p.hostname,port,timeout=timeout)
        wire=None
        timer=None
        try:
            wire=socket.create_connection((ip,port),timeout=timeout)
            if p.scheme=='https':
                wire=TLS.wrap_socket(wire,server_hostname=p.hostname)
            # Guard even a slow drip of header bytes. Keep the physical socket pinned.
            def cut():
                try: wire.shutdown(socket.SHUT_RDWR)
                except OSError: pass
            timer=threading.Timer(remaining(end),cut)
            timer.daemon=True
            timer.start()
            conn.sock=wire
            conn.request('GET',p.path,headers=request_headers(p.hostname))
            res=conn.getresponse()
            hdr=res.headers
            if res.status in (301,302,303,307,308):
                location=hdr.get('Location')
                if not location or hop==2:
                    raise ScanError('La pagina usa troppi reindirizzamenti o non indica la destinazione.')
                next_url=page_url(urljoin(url,location))
                if next_url==url:
                    raise ScanError('La pagina rimanda a sé stessa e non si può verificare.')
                target=urlsplit(next_url)
                if (p.hostname.removeprefix('www.') != target.hostname.removeprefix('www.')
                    or p.scheme=='https' and target.scheme!='https'):
                    raise ScanError('La pagina rimanda a un altro sito. Inserisci direttamente la pagina finale pubblica.')
                url=next_url
                continue
            if res.status!=200:
                return url,hdr,'',res.status
            if hdr.get_content_type() not in ('text/html','application/xhtml+xml'):
                raise ScanError('L’indirizzo non restituisce una pagina HTML.')
            if hdr.get('Content-Encoding','identity').lower() not in ('','identity'):
                raise ScanError('La risposta compressa non è supportata da questo controllo.')
            chunks=[]
            seen=0
            while True:
                remaining(end)
                part=res.read1(min(16_384,MAX_BODY+1-seen))
                if not part: break
                seen+=len(part)
                if seen>MAX_BODY:
                    raise ScanError('La pagina supera il limite del controllo gratuito.')
                chunks.append(part)
            data=b''.join(chunks)
            charset=hdr.get_content_charset() or 'utf-8'
            try: body=data.decode(charset,errors='replace')
            except (LookupError,UnicodeError): body=data.decode('utf-8',errors='replace')
            return url,hdr,body,res.status
        finally:
            if timer: timer.cancel()
            conn.close()
            if wire: wire.close()
    raise ScanError('La pagina non può essere controllata.')

class Signals(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.titles=[]; self.headings=[]; self.canonical=None; self.robot=[]
        self.title=None; self.h1=None; self.skip=0; self.in_head=False
    def handle_starttag(self,tag,attrs):
        a=dict(attrs)
        if tag in ('script','style','template'):
            self.skip+=1
        if self.skip: return
        if tag=='head': self.in_head=True
        if tag=='title' and self.in_head: self.title=[]
        if tag=='h1' and not self.in_head: self.h1=[]
        if self.in_head and tag=='meta' and (a.get('name') or '').lower() in ('robots','googlebot'):
            self.robot.append((a.get('content') or '').lower())
        if self.in_head and tag=='link' and 'canonical' in (a.get('rel') or '').lower().split() and a.get('href'):
            self.canonical=a['href']
    def handle_endtag(self,tag):
        if tag in ('script','style','template'): self.skip=max(0,self.skip-1)
        if self.skip: return
        if tag=='head': self.in_head=False
        if tag=='title' and self.title is not None:
            self.titles.append(' '.join(''.join(self.title).split())); self.title=None
        if tag=='h1' and self.h1 is not None:
            self.headings.append(' '.join(''.join(self.h1).split())); self.h1=None
    def handle_data(self,data):
        if self.skip: return
        if self.title is not None: self.title.append(data)
        if self.h1 is not None: self.h1.append(data)

def issue(title,evidence,next_step):
    return {'title':title,'evidence':evidence,'next':next_step}

def diagnose(url,hdr,body,status):
    result={'url':url,'status':'checked','finding':None}
    if status != 200:
        result.update(status='unverified',finding=issue('La pagina non è stata letta',
                      f'Il sito ha risposto con il codice HTTP {status}.',
                      'Controlla che l’indirizzo pubblico si apra e riprova.'))
        return result
    page=Signals()
    page.feed(body)
    page.close()
    headers=hdr.get_all('X-Robots-Tag',[]) if hasattr(hdr,'get_all') else []
    # Report HTML robots/Googlebot directly, but avoid guessing scoped HTTP directives.
    global_headers=[x.lower() for x in headers if ':' not in x or re.match(r'^\s*googlebot\s*:',x,re.I)]
    if any(re.search(r'\b(?:noindex|none)\b',x) for x in page.robot+global_headers):
        f=issue('La pagina chiede di non essere indicizzata',
                'Ho rilevato una direttiva noindex (o none) rivolta ai motori di ricerca o a Googlebot.',
                'Se è una pagina che vuoi rendere pubblica in ricerca, chiedi al webmaster di verificare che la direttiva sia intenzionale.')
    elif page.canonical and (urlsplit(urljoin(url,page.canonical)).hostname or '').removeprefix('www.') not in ('',(urlsplit(url).hostname or '').removeprefix('www.')):
        f=issue('La pagina indica come principale un altro dominio',
                'Il riferimento canonico nell’HTML punta a un sito diverso.',
                'Chiedi al webmaster se deve essere così o se questa è la pagina da indicare come principale.')
    elif not any(page.titles):
        f=issue('Il titolo della pagina non è presente nell’HTML iniziale',
                'Non ho trovato un elemento title con testo nell’intestazione.',
                'Aggiungi un titolo che spieghi chiaramente quale servizio offre questa pagina.')
    elif all(t.casefold() in ('home','homepage','home page','untitled','senza titolo') for t in page.titles):
        f=issue('Il titolo della pagina è generico',
                'Nell’HTML iniziale il titolo non identifica il servizio o lo studio.',
                'Scrivi un titolo riconoscibile che dica chi sei e che cosa offri.')
    elif not any(page.headings):
        f=issue('Non vedo un’intestazione principale nell’HTML iniziale',
                'Non ho rilevato un titolo H1 con testo prima dell’esecuzione degli script.',
                'Verifica che la pagina mostri subito un titolo che spieghi il servizio, anche nell’HTML iniziale.')
    else: f=None
    result['finding']=f
    return result
