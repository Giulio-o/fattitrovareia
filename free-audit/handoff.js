'use strict';
function target(destination, result){
  if(!destination||result?.status!=='checked'||!result.url) return null;
  try{
    const offer=new URL(destination);
    const page=new URL(result.url);
    const local=offer.hostname==='127.0.0.1'||offer.hostname==='localhost';
    if(!(offer.protocol==='https:'||(local&&offer.protocol==='http:'))||
       offer.username||offer.password||offer.search||offer.hash||
       !['http:','https:'].includes(page.protocol)||page.username||page.password||page.search||page.hash) return null;
    offer.hash=new URLSearchParams({page:page.href}).toString();
    return offer.href;
  }catch{return null;}
}
if(typeof module!=='undefined') module.exports={target};
else globalThis.FTAuditHandoff={target};
