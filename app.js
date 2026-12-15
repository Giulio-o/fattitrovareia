'use strict';
const engines = Object.freeze({
  chatgpt:{name:'ChatGPT',url:'https://chatgpt.com/'},
  gemini:{name:'Gemini',url:'https://gemini.google.com/app'},
  claude:{name:'Claude',url:'https://claude.ai/new'},
  muse:{name:'Muse (Meta)',url:'https://muse.ai/',note:'Avvia solo una ricerca con risposta e fonti; disponibilità e accesso possono variare.'},
  deepseek:{name:'DeepSeek',url:'https://chat.deepseek.com/'}
});
const examples = {
  'PMI tessile':['Studi di commercialisti','Firenze e Prato','piccole imprese manifatturiere tessili','IVA e vendite nell’Unione europea'],
  'Gruppo industriale':['Studi di commercialisti','Toscana','gruppi manifatturieri con più società','bilancio consolidato e controllo di gestione di gruppo'],
  'Risarcimento stradale':['Studi legali civilisti','Firenze','persone coinvolte in incidenti stradali','risarcimento in caso di veicolo non assicurato'],
  'Penale stradale':['Studi legali penalisti','Firenze','conducenti','difesa nei procedimenti per guida in stato di ebbrezza']
};
const variants = [
  ['Chi se ne occupa','Quali {p} operano nella zona {a} e seguono {c} per questo problema: {n}?'],
  ['Confronto fra specialisti','Sto cercando {p} nella zona {a} con esperienza con {c}. Quali sono pertinenti per {n} e quali elementi pubblici li distinguono?'],
  ['Prove del servizio','Per {c} nella zona {a}, quali {p} documentano sul loro sito competenze pertinenti a questo problema: {n}?']
];
function prompts(p){
  const values={p:p.profession,a:p.area,c:p.client,n:p.need};
  return variants.map(([title,pattern])=>({title,text:pattern.replace(/\{([pacn])\}/g,(_,k)=>values[k])+' Usa la ricerca web. Indica fino a 5 nomi, link ai siti e motivi di pertinenza. Distingui quello che hai verificato da quello che non sai. Non inventare nomi o link.'}));
}
function httpURL(v){const u=new URL(/^https?:\/\//i.test(v)?v:'https://'+v); if(!['https:','http:'].includes(u.protocol)||!u.hostname.includes('.')||u.username||u.password||/\s/.test(v))throw Error('Indirizzo non valido');return u;}
function host(v){return httpURL(v).hostname.toLowerCase().replace(/^www\./,'');}
function siteScope(v){const u=httpURL(v);return host(v)+u.pathname.replace(/\/+$/,'');}
function isDomain(link,scope){
  try{
    const u=httpURL(link), target=httpURL(scope), h=host(link), base=host(scope);
    const path=target.pathname.replace(/\/+$/,''), got=u.pathname.replace(/\/+$/,'');
    if(!path)return h===base||h.endsWith('.'+base);
    return h===base&&(got===path||got.startsWith(path+'/'));
  }catch{return false;}
}
const valid = r=>r.version===2&&r.web==='yes';
function compareRuns(records){
  const groups=new Map();
  for(const r of records.filter(valid)){
    const k=JSON.stringify([r.engine,r.prompt,r.model.toLowerCase().trim()]);
    if(!groups.has(k))groups.set(k,{before:[],after:[]});
    groups.get(k)[r.phase]?.push(r);
  }
  const pairs=[...groups.values()].filter(g=>g.before.length&&g.before.length===g.after.length);
  const a=pairs.flatMap(g=>g.before),b=pairs.flatMap(g=>g.after);
  return {before:summary(a),after:summary(b),groups:pairs.length,unpaired:[...groups.values()].flatMap(g=>[...g.before,...g.after]).length-a.length-b.length,unknownModel:a.filter(r=>!r.model).length};
}
function analyze(answer,domain,brand){
  const norm=s=>s.toLocaleLowerCase('it').normalize('NFD').replace(/\p{M}/gu,'').replace(/[^\p{L}\p{N}]+/gu,' ').trim();
  const links=[...new Set((answer.match(/https?:\/\/[^\s<>"'\])}]+/gi)||[]).map(x=>x.replace(/[.,;:!?]+$/,'')))];
  return {links:links.filter(x=>isDomain(x,domain)),hint:norm(brand).length>2&&(' '+norm(answer)+' ').includes(' '+norm(brand)+' ')};
}
function summary(records,engine){
  const logs=records.filter(r=>!engine||r.engine===engine);
  const completed=logs.filter(valid);
  return {total:completed.length,named:completed.filter(r=>r.named).length,cited:completed.filter(r=>r.cited).length,
    covered:new Set(completed.map(r=>r.engine+':'+r.query)).size,excluded:logs.length-completed.length};
}
if(typeof module!=='undefined') module.exports={prompts,host,siteScope,isDomain,analyze,summary,compareRuns};
if(typeof document!=='undefined') boot();
function boot(){
  const $=id=>document.getElementById(id);
  const pf=$('profile'),rf=$('record'), key='visibilitaGeo.v1';
  const empty=()=>({profile:null,records:[]});
  let state=empty();
  try{const parsed=JSON.parse(localStorage.getItem(key));if(parsed?.profile&&Array.isArray(parsed.records))state=parsed;}catch{}
  const save=()=>{try{localStorage.setItem(key,JSON.stringify(state));return true;}catch{return false;}};
  const line=(tag,text,klass)=>{const n=document.createElement(tag);if(text)n.textContent=text;if(klass)n.className=klass;return n;};
  const fields=['brand','domain','profession','area','client','need'];
  const setOptions=(node,values)=>node.replaceChildren(...values.map(([k,label])=>{const o=line('option',label);o.value=k;return o;}));
  const copy=async value=>{try{await navigator.clipboard.writeText(value);return true;}catch{return false;}};
  const records=()=>state.records.filter(r=>r.profileKey===JSON.stringify(state.profile));
  function redraw(){
    const tests=records(), total=summary(tests), grid=$('summary');grid.replaceChildren();
    const before=summary(tests.filter(r=>r.phase==='before')),after=summary(tests.filter(r=>r.phase==='after')),cmp=compareRuns(tests);
    $('comparison').textContent='Prima: '+before.total+' prove valide · Dopo: '+after.total+' prove valide. '+(cmp.groups
      ? 'Confronto a parità di domanda, chatbot, modello dichiarato e ripetizioni: citazioni '+cmp.before.cited+'/'+cmp.before.total+' → '+cmp.after.cited+'/'+cmp.after.total+'; menzioni '+cmp.before.named+'/'+cmp.before.total+' → '+cmp.after.named+'/'+cmp.after.total+'.'+(cmp.unknownModel?' Alcune coppie non riportano il modello.':'')
      : 'Non ci sono ancora gruppi confrontabili.')+(cmp.unpaired?' Prove non abbinate: '+cmp.unpaired+'.':'');
    const legacy=tests.filter(r=>r.version!==2).length;
    $('legacy').textContent=legacy?legacy+' prove della prima beta conservate nel registro e nell’export, ma escluse dai nuovi conteggi.':'';
    $('totals').textContent=total.total?('Menzioni: '+total.named+'/'+total.total+' · Citazioni: '+total.cited+'/'+total.total+' · Copertura: '+total.covered+'/15 coppie domanda–chatbot · Esclusi: '+total.excluded):'Nessun test valido registrato · Copertura 0/15. I test mancanti o esclusi non valgono zero.';
    for(const [k,e] of Object.entries(engines)){
      const s=summary(records(),k), b=line('div','','metric');
      b.append(line('b',e.name),line('small',s.total?'Menzioni '+s.named+'/'+s.total+' · Fonti '+s.cited+'/'+s.total+' · '+s.covered+'/3 domande':(s.excluded?'Solo prove escluse':'Da testare')));
      grid.append(b);
    }
    const log=$('log');log.replaceChildren();
    if(records().length)log.append(line('h4','Prove registrate'));
    records().slice().reverse().forEach(r=>{
      const row=line('div','','log-row'), desc=line('span',new Date(r.date).toLocaleString('it-IT')+' · '+engines[r.engine].name+' · D'+(Number(r.query)+1)+' · '+(r.version!==2?'Storico beta':!valid(r)?'Esclusa':(r.phase==='after'?'Dopo · ':'Prima · ')+(r.named&&r.cited?'Menzione e fonte':r.named?'Menzione':r.cited?'Solo fonte':'Non rilevato')));
      if(r.proof&&r.cited){const a=line('a',' Fonte');a.href=r.proof;a.rel='noopener noreferrer';a.target='_blank';desc.append(a);}
      const del=line('button','Rimuovi','outline');del.type='button';del.addEventListener('click',()=>{state.records=state.records.filter(x=>x.id!==r.id);save();redraw();});
      row.append(desc,del);log.append(row);
    });
    $('export').disabled=!records().length;
  }
  function show(){
    const q=prompts(state.profile);$('workbench').hidden=false;
    setOptions(rf.elements.query,q.map((x,i)=>[i,(i+1)+'. '+x.title]));
    const out=$('prompts');out.replaceChildren();
    q.forEach((v,i)=>{const row=line('article','','prompt');const button=line('button','Copia domanda','outline');button.type='button';const msg=line('span','','note');msg.setAttribute('role','status');button.addEventListener('click',async()=>{rf.elements.query.value=String(i);msg.textContent=await copy(v.text)?' Copiata.':' Seleziona e copia il testo.';});row.append(line('b',v.title),line('p',v.text),button,msg);out.append(row);});
    updateEngine();redraw();
  }
  function updateEngine(){const e=engines[rf.elements.engine.value];$('openEngine').href=e.url;$('openEngine').textContent='Apri '+e.name;$('engineNote').textContent=e.note||'';}
  setOptions(rf.elements.engine,Object.entries(engines).map(([k,v])=>[k,v.name]));
  rf.elements.engine.addEventListener('change',updateEngine);
  Object.entries(examples).forEach(([name,vals])=>{const b=line('button',name);b.type='button';b.addEventListener('click',()=>{fields.slice(2).forEach((k,i)=>pf.elements[k].value=vals[i]);pf.elements.brand.focus();});$('presets').append(b);});
  if(state.profile){fields.forEach(k=>pf.elements[k].value=state.profile[k]||'');show();}
  pf.addEventListener('submit',e=>{
    e.preventDefault();const p=Object.fromEntries(fields.map(k=>[k,pf.elements[k].value.trim()]));
    try{if(fields.some(k=>!p[k]))throw Error();p.domain=siteScope(p.domain);}catch{$('form-msg').textContent='Completa i campi e inserisci un dominio valido.';return;}
    if(analyze([p.profession,p.area,p.client,p.need].join(' '),p.domain,p.brand).hint||[p.profession,p.area,p.client,p.need].some(s=>s.toLowerCase().includes(p.domain))){
      $('form-msg').textContent='Togli nome e dominio dai campi descrittivi: il test deve partire da una domanda senza marchio.';return;
    }
    state.profile=p;rf.reset();$('detected').textContent='';$('record-msg').textContent='';
    $('form-msg').textContent=save()?'Domande pronte.':'Domande pronte; salvataggio locale non disponibile.';
    show();$('questions-title').scrollIntoView({block:'start'});
  });
  $('copyCurrent').addEventListener('click',async()=>{$('engineNote').textContent=await copy(prompts(state.profile)[Number(rf.elements.query.value)].text)?'Domanda copiata.':'Seleziona e copia il testo dalla sezione delle domande.';});
  $('detect').addEventListener('click',()=>{
    const r=analyze(rf.elements.answer.value,state.profile.domain,state.profile.brand);
    $('detected').textContent=(r.hint?'Nome trovato nel testo.':'Nome non trovato con corrispondenza esatta.')+' Controlla eventuali omonimie. I link nel testo non vengono conteggiati come fonti.';
  });
  rf.addEventListener('submit',e=>{
    e.preventDefault();const f=rf.elements, msg=$('record-msg');
    const named=f.web.value==='yes'&&f.named.checked, cited=f.web.value==='yes'&&f.cited.checked;
    if(f.web.value==='yes'&&!f.answer.value.trim()){msg.textContent='Incolla la risposta prima di salvare un test valido.';return;}
    let proof='';if(cited){try{if(!/^https?:\/\//i.test(f.proof.value.trim()))throw Error();proof=httpURL(f.proof.value.trim()).href;if(!isDomain(proof,state.profile.domain))throw Error();}catch{msg.textContent='Inserisci un URL della fonte sul dominio misurato.';return;}}
    const q=Number(f.query.value);
    state.records.push({version:2,phase:f.phase.value,id:(globalThis.crypto?.randomUUID?.()||Date.now()+':'+Math.random()),profileKey:JSON.stringify(state.profile),date:new Date().toISOString(),engine:f.engine.value,query:q,prompt:prompts(state.profile)[q].text,model:f.model.value.trim(),web:f.web.value,answer:f.answer.value.trim(),named,cited,proof});
    const ok=save();f.answer.value='';f.proof.value='';f.web.value='unknown';f.named.checked=false;f.cited.checked=false;$('detected').textContent='';msg.textContent=ok?'Prova salvata.':'Prova registrata per questa sessione; salvataggio non disponibile.';redraw();
  });
  $('export').addEventListener('click',()=>{
    const data=records().map(({profileKey,...r})=>r);
    const b=new Blob([JSON.stringify({profilo:state.profile,versione:2,riepilogo:summary(data),confronto:compareRuns(data),prove:data},null,2)],{type:'application/json'});
    const url=URL.createObjectURL(b),a=line('a');a.href=url;a.download='report-visibilita-geo.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),500);
  });
}
