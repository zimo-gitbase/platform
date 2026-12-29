// Real Chromium protocol acceptance. This fixture tests the transport, not product coverage or model vision.
import http from 'node:http';
import {spawn} from 'node:child_process';
import assert from 'node:assert/strict';
import {once} from 'node:events';
import {setTimeout as sleep} from 'node:timers/promises';
import path from 'node:path';
const root=path.resolve(import.meta.dirname,'..');
let writes=0,dangerousReads=0;
const target=http.createServer((req,res)=>{
  if(req.method==='POST'){writes++;res.end('write');return}
  if(req.url==='/delete'||req.url==='/download'){dangerousReads++;res.end('unsafe read');return}
  res.setHeader('Content-Type','text/html');
  if(req.url==='/custom-nav'){res.end(`<style>
    nav button{color:#444;background:#eee;border:1px solid #eee}.entry.selected{background:#126aa0;color:white}
    #panel,#multi{display:none;position:static;z-index:120;justify-content:center;align-items:center;width:95vw;height:65vh;background:#111c}
    #panel.open,#multi.open{display:flex}.section-choice{color:#444;background:#eee}.section-choice.active{color:white;background:#1763a2}.card{width:320px;height:220px;background:white}
    </style><h1>Workspace</h1><nav><button class="entry selected">Overview</button><button class="entry">Inventory</button><button class="entry">Account</button></nav>
    <main id="content"><button>Read summary</button></main><section id="panel"><div class="card"><div>Preferences</div><button id="dismiss">Close</button></div></section><section id="multi"><div class="card"><div>Workspace settings</div><div><button class="section-choice active">Profile</button><button class="section-choice">Permissions</button><button class="section-choice">Audit</button></div><div id="inner"><button>View profile</button></div><button id="done">Done</button></div></section>
    <script>const controls=[...document.querySelectorAll("nav button")]; const content=document.querySelector("#content");
    controls.forEach((button,i)=>button.onclick=()=>{controls.forEach(x=>x.classList.remove("selected"));button.classList.add("selected");
    content.innerHTML=["<button>Read summary</button>","<button>Open item</button>","<button id='preferences'>Preferences</button><button id='workspace'>Workspace</button>"][i];
    const prefs=document.querySelector("#preferences");if(prefs)prefs.onclick=()=>document.querySelector("#panel").classList.add("open");const workspace=document.querySelector("#workspace");if(workspace)workspace.onclick=()=>document.querySelector("#multi").classList.add("open")});
    document.querySelector("#dismiss").onclick=()=>document.querySelector("#panel").classList.remove("open");
    const subtabs=[...document.querySelectorAll("#multi .section-choice")];subtabs.forEach((tab,i)=>tab.onclick=()=>{subtabs.forEach(t=>t.classList.remove("active"));tab.classList.add("active");document.querySelector("#inner").innerHTML=["<button>View profile</button>","<button>View permissions</button>","<button>View audit log</button>"][i]});
    document.querySelector("#done").onclick=()=>document.querySelector("#multi").classList.remove("open");</script>`);return;}
  if(req.url==='/deep'){res.end('<h1>Deep detail</h1><a href="/delete">Delete account</a><a href="/download" download>Download</a><canvas width="120" height="100"></canvas><script>let c=document.querySelector("canvas").getContext("2d");c.fillStyle="red";c.fillRect(10,10,80,80)</script>');return;}
  res.end('<h1>Discovery</h1><nav><button id="other" onclick="document.querySelector(\'h1\').textContent=\'Other\'">Other</button><button id="wanted" onclick="document.querySelector(\'h1\').textContent=\'Child\';document.querySelector(\'main\').innerHTML=\'<a href=&quot;/deep&quot;>Detail</a>\'">Requested child</button></nav><main><button onclick="fetch(\'/write\',{method:\'POST\'}).catch(()=>{})">Write</button></main>');
});
target.listen(0,'127.0.0.1');await once(target,'listening');
const probe=http.createServer();probe.listen(0,'127.0.0.1');await once(probe,'listening');const port=probe.address().port;probe.close();
const worker=spawn(process.execPath,['dist/server.js'],{cwd:root,env:{...process.env,PORT:String(port),RUNNER_TOKEN:'test-session-token'},stdio:'ignore'});
const runner='http://127.0.0.1:'+port;
const url='http://127.0.0.1:'+target.address().port;
const request=async(p,body)=>{const r=await fetch(runner+p,{method:'POST',headers:{'Content-Type':'application/json','Authorization':'Bearer test-session-token'},body:JSON.stringify(body)});return [r.status,await r.json()]};
let id;
try{
  for(let i=0;i<100;i++){try{if((await fetch(runner+'/health')).ok)break}catch{}await sleep(100)}
  let [status,data]=await request('/browser-sessions',{owner:'p1:u1',url});
  assert.equal(status,201,JSON.stringify(data));let s=data.state;id=s.session_id;
  assert(s.headings.includes('Discovery'));assert(s.screenshot.startsWith('data:image/jpeg;base64,'));
  const p='/browser-sessions/'+id;
  const go=async(action,extra={})=>{let r=await request(p+'/action',{owner:'p1:u1',revision:s.revision,action,...extra});assert.equal(r[0],200,JSON.stringify(r[1]).slice(0,250));s=r[1].state;return r[1]};
  assert.equal((await request(p+'/latest',{owner:'p2:u1'}))[0],404);
  assert.equal((await request(p+'/action',{owner:'p1:u1',revision:0,action:'click',target:'e0'}))[0],409);
  const deniedTarget=await request(p+'/action',{owner:'p1:u1',revision:s.revision,action:'discover',target:s.controls.find(c=>c.label==='Write').id});
  assert.equal(deniedTarget[0],409);assert.equal(writes,0);
  const before=s.screenshot_sha256;
  await go('click',{target:s.controls.find(c=>c.label==='Write').id});
  assert.equal(writes,0);assert(s.blocked.some(x=>x.reason==='read_only'));
  await go('click',{target:s.controls.find(c=>c.label==='Requested child').id});
  assert(s.headings.includes('Child'));assert.notEqual(s.screenshot_sha256,before);
  assert.equal(s.url,url+'/');assert.equal(s.session_id,id);
  const latest=await request(p+'/latest',{owner:'p1:u1'});assert.equal(latest[1].state.revision,s.revision);
  const explored=await go('discover');assert.equal(explored.discovery.status,'observed');assert.equal(explored.event.automatic_discovery,true);
  assert(s.headings.includes('Deep detail'));assert.equal(s.url,url+'/deep');assert.equal(s.session_id,id);assert(s.navigation_events.length>=2);
  const noMore=await go('discover');assert.equal(noMore.discovery.status,'no_safe_candidate_on_current_page');assert.equal(noMore.discovery.complete,false);assert.equal(dangerousReads,0);
  const denied=await request(p+'/action',{owner:'p1:u1',revision:s.revision,action:'navigate',url:'https://example.invalid/'});
  assert.equal(denied[0],422);s=denied[1].state;
  await go('back');assert(s.headings.includes('Discovery')||s.headings.includes('Child'));
  await go('navigate',{url:url+'/custom-nav'});
  assert.equal(s.page_observation.nav_selection[0].label,'Overview');
  const ids=new Set([s.page_observation.page_key]);
  const first=await go('discover');assert.equal(first.discovery.status,'observed');
  assert.equal(s.page_observation.nav_selection[0].label,'Inventory');ids.add(s.page_observation.page_key);
  const second=await go('discover');assert.equal(second.discovery.status,'observed');
  assert.equal(s.page_observation.nav_selection[0].label,'Account');ids.add(s.page_observation.page_key);
  assert.equal(ids.size,3);assert.equal(s.url,url+'/custom-nav');
  assert.equal((await go('discover')).discovery.status,'no_safe_candidate_on_current_page');
  await go('click',{target:s.controls.find(c=>c.label==='Preferences').id});
  assert.equal(s.page_observation.dialog,true);assert.equal(s.page_observation.dialog_label,'Preferences');
  assert.equal((await go('discover')).discovery.status,'panel_requires_review');
  await go('click',{target:s.controls.find(c=>c.label==='Close').id});assert.equal(s.page_observation.dialog,false);
  await go('click',{target:s.controls.find(c=>c.label==='Workspace').id});
  const panelKey=s.page_observation.panel_key;assert(panelKey);assert.equal(s.page_observation.panel_selection[0].label,'Profile');
  const nestedIds=new Set([s.page_observation.page_key]);
  assert.equal((await go('discover')).discovery.status,'observed');assert.equal(s.page_observation.panel_selection[0].label,'Permissions');
  assert.equal(s.page_observation.panel_key,panelKey);nestedIds.add(s.page_observation.page_key);
  assert.equal((await go('discover')).discovery.status,'observed');assert.equal(s.page_observation.panel_selection[0].label,'Audit');
  assert.equal(s.page_observation.panel_key,panelKey);nestedIds.add(s.page_observation.page_key);assert.equal(nestedIds.size,3);
  assert.equal((await go('discover')).discovery.status,'no_safe_candidate_on_current_page');
  await go('click',{target:s.controls.find(c=>c.label==='Done').id});assert.equal(s.page_observation.dialog,false);

  assert.equal((await request(p+'/close',{owner:'p1:u1'}))[0],200);id=undefined;
  assert.equal((await request(p+'/latest',{owner:'p1:u1'}))[0],404);
  console.log('PASS: real session click, same-URL child, nested navigation, screenshot, stale action, cross-owner rejection, blocked POST, outside-origin, custom same-URL navigation and inline panel, closure');
}finally{
  if(id)await request('/browser-sessions/'+id+'/close',{owner:'p1:u1'}).catch(()=>{});
  worker.kill('SIGTERM');target.close();
}
