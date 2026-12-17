'use strict';
const input=document.querySelector('#page');
if(input&&!input.value){
  try{
    const value=new URLSearchParams(location.hash.slice(1)).get('page');
    if(value&&value.length<=500){
      const url=new URL(value);
      if(['http:','https:'].includes(url.protocol)&&!url.username&&!url.password&&!url.search&&!url.hash)
        input.value=value;
    }
  }catch{}
}
if(location.hash) history.replaceState(null,'',location.pathname);
