const test=require('node:test');
const assert=require('node:assert/strict');
const {siteScope,isDomain,analyze,summary,compareRuns}=require('../app.js');
const before={version:2,phase:'before',engine:'claude',query:0,prompt:'Domanda neutra',model:'Modello X',web:'yes',named:false,cited:false};
const after={...before,phase:'after',cited:true};
test('shared hosting: matches a path boundary, not a sibling or similar prefix',()=>{
  const scope=siteScope('https://giulio-o.github.io/visibilita-geo/');
  assert.equal(isDomain('https://giulio-o.github.io/sbrigofacile-demo/',scope),false);
  assert.equal(isDomain('https://giulio-o.github.io/visibilita-geo-falso/',scope),false);
  assert.equal(isDomain('https://giulio-o.github.io/visibilita-geo',scope),true);
  assert.equal(isDomain('https://giulio-o.github.io/visibilita-geo/casi?ref=2',scope),true);
  assert.equal(isDomain('https://giulio-o.github.io.falso.it/visibilita-geo',scope),false);
});
test('domain-only target accepts real subdomains, not suffix lookalikes',()=>{
  assert.equal(isDomain('https://www.fonti.esempio.it/fonte','esempio.it'),true);
  assert.equal(isDomain('https://falsoesempio.it/fonte','esempio.it'),false);
});
test('an URL in pasted response does not imply a verified citation',()=>{
  assert.equal(analyze('Studio Rossi: https://esempio.it/','esempio.it','Studio Rossi').hint,true);
  assert.equal(summary([{...before,answer:'Studio Rossi: https://esempio.it/'}]).cited,0);
});
test('unverified, blocked and legacy records are excluded',()=>{
  assert.equal(summary([before,{...after,web:'unknown'},{...after,web:'blocked'},{...after,version:undefined}]).total,1);
});
test('comparison only includes equal repetition counts for same engine, prompt and model',()=>{
  assert.equal(compareRuns([before,after]).after.cited,1);
  assert.equal(compareRuns([before,after,after]).groups,0);
  assert.equal(compareRuns([before,{...after,engine:'gemini'}]).groups,0);
  assert.equal(compareRuns([before,{...after,prompt:'Altra domanda'}]).groups,0);
  assert.equal(compareRuns([before,{...after,model:'Diverso'}]).groups,0);
});
