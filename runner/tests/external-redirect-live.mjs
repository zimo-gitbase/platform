import http from 'node:http';
import {once} from 'node:events';
import assert from 'node:assert/strict';
import {handleBrowserSession} from '../dist/browser_sessions.js';
let outsideHits=0;
const other=http.createServer((q,r)=>{outsideHits++;r.end('outside')});
const server=http.createServer((q,r)=>{
  if(q.url==='/'){r.setHeader('content-type','text/html');r.end('<h1>Start</h1><button id="go">Cross redirect</button><button id="same">Same redirect</button><script>go.onclick=()=>fetch("/cross").catch(()=>{});same.onclick=()=>fetch("/internal").then(r=>r.text()).then(t=>document.querySelector("h1").textContent=t)</script>');return}
  if(q.url==='/cross'){r.writeHead(302,{Location:otherUrl+'/secret'});r.end();return}
  if(q.url==='/internal'){r.writeHead(302,{Location:'/ok'});r.end();return}
  r.end('Same origin success');
});
const runner=http.createServer((q,r)=>handleBrowserSession(q,r,q.url.slice(1).split('/'),false));
const listen=async s=>{s.listen(0,'127.0.0.1');await once(s,'listening');return 'http://127.0.0.1:'+s.address().port};
const otherUrl=await listen(other),url=await listen(server),base=await listen(runner);let id;
const request=async(path,body={})=>{const r=await fetch(base+'/browser-sessions'+path,{method:'POST',body:JSON.stringify({owner:'p1:u1',...body})});const d=await r.json();assert(r.ok,JSON.stringify(d).slice(0,300));return d.state};
try{
 let state=await request('',{url});id=state.session_id;
 const click=async label=>{state=await request('/'+id+'/action',{action:'click',revision:state.revision,target:state.controls.find(c=>c.label===label).id})};
 await click('Cross redirect');assert.equal(outsideHits,0);assert(state.blocked.some(r=>r.reason==='outside_origin_redirect'));
 await click('Same redirect');assert(state.headings.includes('Same origin success'));assert.equal(outsideHits,0);
 console.log('PASS live Chromium blocks cross-origin redirects and preserves same-origin redirects');
}finally{if(id)await request('/'+id+'/close').catch(()=>{});for(const s of [server,other,runner]){s.closeAllConnections();s.close()}}
