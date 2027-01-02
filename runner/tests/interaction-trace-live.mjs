// Real Chromium, local regression fixture. Deliberately identical URLs, different initiators.
import http from 'node:http';
import { once } from 'node:events';
import { createHash } from 'node:crypto';
import assert from 'node:assert/strict';
import { handleBrowserSession } from '../dist/browser_sessions.js';

const script = [
  'function read(){ return fetch("/list?sort=private_value") }',
  'function openList(){ read(); setTimeout(read,0); document.querySelector("h1").textContent="Results" }',
  'document.querySelector("#open").addEventListener("click",openList);',
  'document.querySelector("#next").onclick=function advance(){',
  '  const xhr=new XMLHttpRequest(); xhr.open("GET","/next"); xhr.send();',
  '  fetch("/mutate",{method:"POST"}).catch(()=>{});',
  '  fetch("/old");',
  '  document.querySelector("#background").click();',
  '};',
  'document.querySelector("#background").onclick=read;',
  'document.querySelector("#filter").oninput=()=>fetch("/filter");',
].join('\n');
let list=0,writes=0,release;
const site=http.createServer((req,res)=>{
  if(req.method==='POST') writes++;
  if(req.url==='/') {
    res.setHeader('content-type','text/html');
    res.end('<h1>Start</h1><button id="open"><span>Open</span></button><button id="next">Next</button><button id="background">Other</button><input id="filter" aria-label="Filter"><script src="/app.js"></script>');
    return;
  }
  if(req.url==='/app.js'){res.setHeader('content-type','application/javascript');res.end(script);return;}
  if(req.url==='/old'){res.writeHead(302,{Location:'/new'});res.end();return;}
  res.setHeader('content-type','application/json');
  if(req.url.startsWith('/list') && ++list===1){
    release=()=>{res.statusCode=409;res.end('{"conflict":"private_body","access_token":"private_value"}');};
    return;
  }
  res.end('{"items":[]}');
});
const runner=http.createServer((req,res)=>handleBrowserSession(req,res,req.url.slice(1).split('/'),false));
const listen=async s=>{s.listen(0,'127.0.0.1');await once(s,'listening');return 'http://127.0.0.1:'+s.address().port;};
const url=await listen(site),base=await listen(runner);
let id='';
const send=async (path,body={})=>{
  const res=await fetch(base+'/browser-sessions'+path,{method:'POST',body:JSON.stringify({owner:'p1:u1',...body})});
  const data=await res.json();assert(res.ok,JSON.stringify(data).slice(0,220));return data.state;
};
try {
  let state=await send('',{url}); id=state.session_id;
  const act=async(action,label,extra={})=>{
    state=await send('/'+id+'/action',{action,revision:state.revision,target:state.controls.find(c=>c.label===label)?.id,...extra});
    return state.interaction_trace;
  };
  const initial=await act('click','Open');
  assert.equal(initial.capture,'chromium');
  const [first]=initial.actions;
  assert.equal(first.control.dom_id,'open',JSON.stringify(first));
  assert.equal(first.handlers[0]?.symbol,'openList',JSON.stringify(first));
  assert.equal(first.handlers[0].line,2);
  assert.equal(first.handlers[0].sha256,createHash('sha256').update(script).digest('hex'));
  assert.equal(first.requests.length,1,JSON.stringify(first));
  assert.equal(first.requests[0].outcome,'pending');
  assert.deepEqual(first.requests[0].query_keys,['sort']);
  assert.deepEqual(first.requests[0].stack.map(f=>[f.symbol,f.line]),[['read',1],['openList',2]]);
  assert.equal(initial.unlinked_requests,1);
  const next=await act('click','Next');
  release();
  const trace=await act('fill','Filter',{value:'private_input'});
  const [a,b,c]=trace.actions;
  assert.equal(a.requests[0].request_id,first.requests[0].request_id);
  assert.equal(a.requests[0].status,409);
  assert.equal(a.requests[0].outcome,'received');
  assert.deepEqual(a.requests[0].response_keys,['conflict']);
  assert.equal(a.requests[0].response_keys_complete,false);
  assert.equal(a.requests[0].query_keys_complete,true);
  assert.deepEqual(b.requests.map(q=>[q.path,q.outcome]).sort(),[
    ['/mutate','failed_or_blocked'],['/next','received'],['/old','redirect_not_traced']]);
  assert.equal(b.requests.find(q=>q.path==='/next').transport,'XHR');
  assert.equal(next.unlinked_requests,2);
  assert.equal(c.requests[0].event,'input');
  assert.equal(state.traffic.find(q=>q.status===409).action_sequence,a.sequence);
  assert(!JSON.stringify(trace).includes('private_'));
  assert.equal(writes,0);
  console.log('PASS Chromium action identity, registered listener, Fetch/XHR stacks, late response, redirect, redaction, blocked write, timer and synthetic-event exclusion');
} finally {
  if(id)await send('/'+id+'/close').catch(()=>{});
  site.closeAllConnections();site.close();runner.close();
}
