'use strict';
const form=document.querySelector('#check');
const id=x=>document.getElementById(x);
const offerLink=id('offer-link');
const choice=globalThis.FTAuditHandoff;
form.addEventListener('submit',async e=>{
  e.preventDefault();
  const button=form.querySelector('button');
  button.disabled=true; id('result').hidden=true; offerLink.hidden=true; offerLink.removeAttribute('href');
  id('status').textContent='Sto leggendo la pagina pubblica…';
  try {
    const r=await fetch('/check',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({url:id('site').value.trim()}),signal:AbortSignal.timeout(14000)});
    const data=await r.json();
    if(!r.ok) throw Error(data.error||'Controllo non disponibile.');
    id('out-title').textContent=data.finding?.title||'Non ho rilevato problemi nei controlli eseguiti';
    id('out-url').textContent='Pagina: '+data.url;
    id('out-proof').textContent=data.finding?.evidence||'Ho controllato direttive di indicizzazione, titolo e intestazione nell’HTML iniziale.';
    id('out-next').textContent=data.finding?.next||'Puoi ora fare il test guidato su Google per misurare la visibilità reale.';
    const handoff=choice?.target(offerLink.dataset.checkout,data);
    if(handoff){offerLink.href=handoff;offerLink.hidden=false;}
    id('result').hidden=false;
    id('status').textContent=data.status==='checked'?'Risultato pronto.':'Non verificato.';
  } catch(error) {
    id('status').textContent=error.name==='TimeoutError'||error instanceof SyntaxError||
        error instanceof TypeError?'Controllo non disponibile. Riprova tra poco.':error.message;
  } finally { button.disabled=false; }
});
