const test=require('node:test');
const assert=require('node:assert/strict');
const {target}=require('./handoff.js');
test('only an opted-in, verified page is handed off via a fragment',()=>{
 const page='https://esempio.it/consulenza';
 const url=new URL(target('http://127.0.0.1:8098/',{status:'checked',url:page}));
 assert.equal(url.search,''); assert.equal(new URLSearchParams(url.hash.slice(1)).get('page'),page);
 assert.equal(target('',{status:'checked',url:page}),null);
 assert.equal(target('https://staging.esempio.it/',{status:'unverified',url:page}),null);
 assert.equal(target('http://staging.esempio.it/',{status:'checked',url:page}),null);
 assert.equal(target('https://staging.esempio.it/',{status:'checked',url:page+'?code=x'}),null);
});
