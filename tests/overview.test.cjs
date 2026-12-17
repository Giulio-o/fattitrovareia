const {test}=require('node:test');
const assert=require('node:assert/strict');
const {prompts,overviewSummary,overviewLabel,compareRuns}=require('../app.js');
const observation=(overview,cited,phase='before')=>({version:2,engine:'googleAio',overview,cited,named:false,phase,web:'not-applicable'});
test('Google uses the same unbranded question without chatbot instructions',()=>{
  const p={brand:'Studio Demo',domain:'example.com',profession:'commercialisti',area:'Prato',client:'PMI tessili',need:'IVA UE'};
  assert.equal(prompts(p,true).length,3);
  for(const [i,q] of prompts(p,true).entries()){
    assert.equal(q.text,prompts(p)[i].text.split(' Usa la ricerca web.')[0]);
    assert.doesNotMatch(q.text,/Studio Demo|example\.com/);
  }
});
test('Overview absence and unverifiable are not uncited appearances',()=>{
  const data=[observation('present',true),observation('present',false),observation('absent',true),observation('unknown',true),{engine:'chatgpt',version:2,cited:true}];
  assert.deepEqual(overviewSummary(data),{observed:3,appeared:2,absent:1,cited:1,named:0,excluded:1});
  assert.equal(overviewLabel(data[1]),'Riquadro apparso · nessun link allo studio');
  assert.equal(overviewLabel(data[2]),'Riquadro non apparso');
});
test('Google observations cannot enter chatbot before-and-after counts',()=>{
  const data=['before','after'].map(phase=>({...observation('present',true,phase),web:'yes'}));
  assert.equal(compareRuns(data).groups,0);
});
