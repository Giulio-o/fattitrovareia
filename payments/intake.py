"""One reviewed scope per sandbox purchase; no network access."""
import base64
import hashlib
import hmac
import json
import re
import secrets
import time
from urllib.parse import urlsplit, urlunsplit

FIELDS=('page','service','area')
LABELS={'page':'Pagina pubblica','service':'Servizio da valorizzare','area':'Zona'}
LIMITS={'page':500,'service':110,'area':80}

def validated(fields):
    vals={}
    for k in FIELDS:
        s=fields.get(k,'').strip()
        if not s or len(s)>LIMITS[k] or re.search(r'[\x00-\x1f\x7f]',s):
            raise ValueError('Completa pagina, servizio e zona.')
        vals[k]=s
    u=vals['page']
    if '\\' in u or re.search(r'\s',u):
        raise ValueError('Indirizzo pubblico non valido.')
    p=urlsplit(u if '://' in u else 'https://'+u)
    host=(p.hostname or '').encode('idna').decode('ascii').lower().rstrip('.')
    if (p.scheme not in ('http','https') or p.username is not None or p.password is not None
        or p.query or p.fragment or '%' in p.netloc
        or (p.port is not None and p.port!=(443 if p.scheme=='https' else 80))
        or not re.fullmatch(r'(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{1,62}',host)
        or host.endswith(('.local','.internal','.localhost','.test','.example','.invalid','.onion','.lan','.home','.arpa'))):
        raise ValueError('Usa un indirizzo pubblico senza parametri, password o ancore.')
    vals['page']=urlunsplit((p.scheme,host,p.path or '/', '', ''))
    return vals

def sign(key, offer, scope, now=None):
    data={'offer':offer,'scope':scope,'time':int(time.time() if now is None else now),'key':secrets.token_hex(16)}
    body=base64.urlsafe_b64encode(json.dumps(data,separators=(',',':'),ensure_ascii=False).encode()).decode().rstrip('=')
    mac=hmac.new(key,body.encode(),hashlib.sha256).hexdigest()
    return body+'.'+mac

def checked(key, token, now=None):
    if not isinstance(token,str) or len(token)>3200 or not re.fullmatch(r'[A-Za-z0-9_-]+\.[0-9a-f]{64}',token):
        raise ValueError('Riepilogo non valido.')
    body,mac=token.split('.')
    if not hmac.compare_digest(mac,hmac.new(key,body.encode(),hashlib.sha256).hexdigest()):
        raise ValueError('Riepilogo non valido.')
    data=json.loads(base64.urlsafe_b64decode(body+'='*(-len(body)%4)))
    if not 0 <= int(time.time() if now is None else now)-data['time'] <= 900:
        raise ValueError('Riepilogo scaduto; controlla i dati e riprova.')
    return data['offer'], validated(data['scope']),data['key']
