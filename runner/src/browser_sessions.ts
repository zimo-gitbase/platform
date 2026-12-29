/** Persistent, bounded Chromium sessions. The command caller never supplies executable JS. */
import * as http from 'http';
import * as crypto from 'crypto';
import type { ElementHandle, Page } from '@playwright/test';
import { browserManager, type ManagedBrowser, type ManagedContext } from './browser';

type Json = Record<string, any>;
type Control = { id: string; tag: string; label: string; role: string; type: string; href: string; disabled: boolean; region: string; box: {x:number;y:number;width:number;height:number}|null };
type Session = {
  id: string; owner: string; origin: string; allowWrites: boolean; browser: ManagedBrowser;
  context: ManagedContext; page: Page; rev: number; busy: boolean; touched: number;
  latest: Json; controls: Map<string, ElementHandle>; blocked: Json[]; traffic: Json[];
  events: Json[]; sequence: number; closed: boolean; root?: Json; sourceSnapshot?:Json; blockedTotal:number;
};
const sessions = new Map<string, Session>();
const MAX_SESSIONS = 6;
const IDLE_MS = 15 * 60_000;
let opening = 0;
const viewport = { width: 1280, height: 800 };
const selector = 'a[href],button,input:not([type=hidden]),textarea,select,[role=button],[role=link],[role=tab],[role=menuitem],[contenteditable=true]';

class InputError extends Error { constructor(public status:number,message:string){super(message);} }
const check = (ok:unknown, status:number, message:string) => { if(!ok) throw new InputError(status,message); };
function urlFor(raw:unknown, origin?:string): URL {
  check(typeof raw === 'string' && raw.length <= 2000,400,'invalid URL');
  let u: URL;
  try { u = new URL(raw as string); } catch { throw new InputError(400,'invalid URL'); }
  check(['http:','https:'].includes(u.protocol)&&!u.username&&!u.password,400,'only HTTP(S) without embedded credentials');
  check(!['169.254.169.254','metadata.google.internal','100.100.100.200'].includes(u.hostname.toLowerCase()),403,'metadata endpoint forbidden');
  if(origin) check(u.origin===origin,403,'outside approved origin');
  return u;
}
function cleanUrl(raw:string, origin:string):string {
  try { const u=new URL(raw); return u.origin===origin ? u.origin+u.pathname+u.hash.split('?')[0] : '[outside origin]'; } catch{return '';}
}
function note(arr:Json[],row:Json){arr.push(row);if(arr.length>100)arr.shift();}
function ownerOf(body:Json):string {
  check(typeof body.owner==='string' && /^[a-zA-Z0-9:_-]{1,90}$/.test(body.owner),400,'owner required');
  return body.owner;
}
async function dispose(s:Session) {
  if(s.closed)return;
  s.closed=true;sessions.delete(s.id);
  await s.context.close().catch(()=>undefined);
  await s.browser.close().catch(()=>undefined);
}
const timer=setInterval(()=>{for(const s of sessions.values())if(!s.busy&&Date.now()-s.touched>IDLE_MS)void dispose(s);},60_000);timer.unref();

async function snapshot(s:Session):Promise<Json>{
  for(const h of s.controls.values())await h.dispose().catch(()=>undefined);
  s.controls.clear();s.rev+=1;
  const p=s.page;
  // The screenshot is from this exact page/context; never a browser opened by the other client.
  const handles=await p.locator(selector).elementHandles();
  const rows:Control[]=[];
  try{
    for(const h of handles.slice(0,250)){
      if(rows.length>=80)break;
      const row=await h.evaluate((node:Element)=>{
        const el=node as HTMLElement;const r=el.getBoundingClientRect();const st=getComputedStyle(el);
        if(!el.isConnected||r.width<=0||r.height<=0||st.visibility==='hidden'||st.display==='none')return null;
        const input=el as HTMLInputElement;
        const label=el.getAttribute('aria-label')||input.labels?.[0]?.textContent||el.getAttribute('placeholder')||el.textContent||el.getAttribute('title')||'';
        const href=el.getAttribute('href')||'';
        const nav=el.closest('nav,[role=navigation],header,aside,main,[role=main],[role=tablist]');
        return {tag:el.tagName.toLowerCase(),label:String(label).trim().replace(/\s+/g,' ').slice(0,100),
          role:el.getAttribute('role')||'',type:el.getAttribute('type')||'',href,disabled:Boolean(input.disabled)||el.getAttribute('aria-disabled')==='true',
          region:nav ? (nav.getAttribute('role')||nav.tagName.toLowerCase()) : '',
          box: r.bottom>=0&&r.right>=0&&r.top<innerHeight&&r.left<innerWidth ? {x:Math.round(r.x),y:Math.round(r.y),width:Math.round(r.width),height:Math.round(r.height)}:null};
      }).catch(()=>null);
      if(!row)continue;
      const id='e'+rows.length;
      let href='';
      if(row.href){try{href=cleanUrl(new URL(row.href,p.url()).href,s.origin)}catch{/* unresolved */}}
      rows.push({...row,id,href});s.controls.set(id,h);
    }
  }finally{for(const h of handles)if(!Array.from(s.controls.values()).includes(h))await h.dispose().catch(()=>undefined);}
  const semantic=await p.evaluate(()=>{
    const safe=(el:Element)=>!!(el as HTMLElement).getClientRects().length&&getComputedStyle(el).visibility!=='hidden';
    const text=(el:Element)=>(el.textContent||'').trim().replace(/\s+/g,' ').slice(0,120);
    return {headings:Array.from(document.querySelectorAll('h1,h2,h3,[role=heading]')).filter(safe).map(text).filter(Boolean).slice(0,24),
      breadcrumbs:Array.from(document.querySelectorAll('[aria-label*=breadcrumb i],.el-breadcrumb,[role=navigation][aria-label*=path i]')).filter(safe).map(text).filter(Boolean).slice(0,8),
      dialogs:Array.from(document.querySelectorAll('[role=dialog],dialog[open]')).filter(safe).map(text).filter(Boolean).slice(0,5),
      active:Array.from(document.querySelectorAll('[aria-current=page],[role=tab][aria-selected=true]')).filter(safe).map(text).filter(Boolean).slice(0,10)};
  });
  const image=await p.screenshot({type:'jpeg',quality:65,timeout:8000});
  const url=cleanUrl(p.url(),s.origin);
  const fingerprint=crypto.createHash('sha256').update(JSON.stringify([url,semantic,rows.map(c=>[c.tag,c.label,c.role,c.region,c.href])])).digest('hex').slice(0,24);
  const title=(await p.title()).slice(0,160);
  const pageKey=crypto.createHash('sha256').update(JSON.stringify([url,semantic.headings,semantic.breadcrumbs,semantic.active.map(t=>t.replace(/\s*[（(]\d+[）)]$/,'').trim())])).digest('hex').slice(0,24);
  const observation={page_key:pageKey,url,title,headings:semantic.headings,breadcrumbs:semantic.breadcrumbs,
    active:semantic.active,dialog:semantic.dialogs.length>0,revision:s.rev};
  if(!s.root)s.root=observation;
  s.latest={session_id:s.id,revision:s.rev,view_id:fingerprint,url,title,viewport,root_observation:s.root,page_observation:observation,source_snapshot:s.sourceSnapshot,
    ...semantic,controls:rows,screenshot:'data:image/jpeg;base64,'+image.toString('base64'),
    screenshot_sha256:crypto.createHash('sha256').update(image).digest('hex'),captured_at:new Date().toISOString(),allow_writes:s.allowWrites,
    blocked:s.blocked.slice(-20),traffic:s.traffic.slice(-40),events:s.events.slice(-60)};
  return s.latest;
}
async function open(body:Json){
  const owner=ownerOf(body);const u=urlFor(body.url);
  check(sessions.size+opening<MAX_SESSIONS,429,'browser session capacity reached');
  if(body.allow_writes!==undefined)check(typeof body.allow_writes==='boolean',400,'allow_writes must be boolean');
  opening++;let browser:ManagedBrowser|undefined;let s:Session|undefined;
  try{
    browser=await browserManager.launch();
    const context=await browser.newContext({viewport,acceptDownloads:false,serviceWorkers:'block'});
    const page=await context.newPage();
    s={id:crypto.randomUUID(),owner,origin:u.origin,allowWrites:body.allow_writes===true,browser,context,page,
      rev:0,busy:true,touched:Date.now(),latest:{},controls:new Map(),blocked:[],traffic:[],events:[],sequence:0,closed:false,blockedTotal:0,sourceSnapshot:body.source_snapshot&&typeof body.source_snapshot==='object'?{runtime_id:body.source_snapshot.runtime_id,source_id:body.source_snapshot.source_id,commit:body.source_snapshot.commit}:undefined};
    const active=s;
    await context.context.route('**/*',async route=>{
      const req=route.request();let allowed=false;
      try{allowed=new URL(req.url()).origin===active.origin;}catch{/* blocked */}
      const method=req.method().toUpperCase();
      if(!allowed||(!active.allowWrites&&!['GET','HEAD','OPTIONS'].includes(method))){
        active.blockedTotal++;note(active.blocked,{method,url:cleanUrl(req.url(),active.origin),reason:allowed?'read_only':'outside_origin'});await route.abort();
      }else await route.continue();
    });
    await context.context.routeWebSocket('**/*',ws=>{
      let allowed=false;try{const x=new URL(ws.url());x.protocol=x.protocol==='wss:'?'https:':'http:';allowed=x.origin===active.origin;}catch{/* blocked */}
      if(active.allowWrites&&allowed)ws.connectToServer();else ws.close();
    });
    context.context.on('page',p=>{if(p!==page)void p.close().catch(()=>undefined);});
    page.on('download',d=>{active.blockedTotal++;note(active.blocked,{reason:'download'});void d.cancel().catch(()=>undefined);});
    page.on('dialog',d=>void d.dismiss().catch(()=>undefined));
    page.on('response',r=>{const q=r.request();if(['xhr','fetch','document'].includes(q.resourceType()))
      note(active.traffic,{method:q.method(),url:cleanUrl(r.url(),active.origin),status:r.status(),action_sequence:active.sequence,association:'time_window_only'});});
    await page.goto(u.href,{waitUntil:'domcontentloaded',timeout:15000});
    await page.waitForLoadState('networkidle',{timeout:2000}).catch(()=>undefined);
    const state=await snapshot(s);sessions.set(s.id,s);s.busy=false;return state;
  }catch(e){if(s)await dispose(s);else if(browser)await browser.close().catch(()=>undefined);throw e;}finally{opening--;}
}
function requireSession(id:string,owner:string){
  const s=sessions.get(id);
  check(s&&s.owner===owner&&!s.closed,404,'browser session not found');
  return s!;
}
async function act(s:Session,body:Json){
  const action=String(body.action||'');
  check(['snapshot','click','click_point','fill','press','back','navigate','scroll','wait'].includes(action),400,'unsupported action');
  check(!s.busy,409,'session busy');
  if(action!=='snapshot')check(Number.isInteger(body.revision)&&body.revision===s.rev,409,'stale snapshot; refresh first');
  s.busy=true;s.touched=Date.now();const before=s.latest;
  let target='',error='',started=Date.now();s.sequence++;
  const blockStart=s.blockedTotal;let control:Json|undefined;
  try{
    if(action==='click'||action==='fill'||action==='press'){
      const h=s.controls.get(String(body.target||''));check(h,400,'target not in current snapshot');
      const c=(before.controls as Control[]).find(x=>x.id===body.target)!;target=c.label||c.id;control={label:c.label,tag:c.tag,role:c.role,region:c.region,href:c.href};
      check(!c.disabled,400,'control disabled');
      if(action==='click')await h!.click({timeout:5000});
      else if(action==='fill'){check(typeof body.value==='string'&&body.value.length<=2000,400,'invalid input');await h!.fill(body.value,{timeout:5000});}
      else{check(['Enter','Tab','Escape','ArrowUp','ArrowDown','ArrowLeft','ArrowRight','Space'].includes(body.key),400,'unsupported key');await h!.press(body.key,{timeout:5000});}
    }else if(action==='click_point'){
      check(Number.isFinite(body.x)&&Number.isFinite(body.y)&&body.x>=0&&body.x<viewport.width&&body.y>=0&&body.y<viewport.height,400,'outside viewport');
      target='pixel';
      const hits=(before.controls as Control[]).filter(c=>c.box&&body.x>=c.box.x&&body.x<c.box.x+c.box.width&&body.y>=c.box.y&&body.y<c.box.y+c.box.height);
      if(hits.length===1){const c=hits[0];control={label:c.label,tag:c.tag,role:c.role,region:c.region,href:c.href};}
      await s.page.mouse.click(body.x,body.y);
    }else if(action==='navigate'){const u=urlFor(body.url,s.origin);target=cleanUrl(u.href,s.origin);await s.page.goto(u.href,{waitUntil:'domcontentloaded',timeout:15000});}
    else if(action==='back')await s.page.goBack({waitUntil:'domcontentloaded',timeout:10000});
    else if(action==='scroll'){check(Number.isFinite(body.delta)&&Math.abs(body.delta)<=1800,400,'invalid scroll delta');await s.page.mouse.wheel(0,body.delta);}
    else if(action==='wait'){check(Number.isInteger(body.ms)&&body.ms>=0&&body.ms<=2000,400,'invalid wait');await new Promise(r=>setTimeout(r,body.ms));}
    if(action!=='snapshot')await s.page.waitForLoadState('networkidle',{timeout:1600}).catch(()=>undefined);
  }catch(e){error=e instanceof InputError?e.message:'browser action failed';}
  try{
    const state=await snapshot(s);
    const event={sequence:s.sequence,action,target,from_view:before.view_id,to_view:state.view_id,from_url:before.url,to_url:state.url,
      from_revision:before.revision,to_revision:state.revision,from_page:before.page_observation,to_page:state.page_observation,control,status:error?'failed':s.blockedTotal>blockStart?'blocked_requests':'performed',
      error,latency_ms:Date.now()-started,assertion_result:'not_checked'};
    note(s.events,event);state.events=s.events.slice(-60);return {ok:!error,state,event};
  }catch{await dispose(s);throw new InputError(502,'browser snapshot failed; session closed');}
  finally{s.busy=false;s.touched=Date.now();}
}
async function read(req:http.IncomingMessage):Promise<Json>{
  const chunks:Buffer[]=[];let n=0;
  for await(const chunk of req){const b=Buffer.isBuffer(chunk)?chunk:Buffer.from(chunk);n+=b.length;check(n<=64*1024,413,'request too large');chunks.push(b);}
  let data:unknown;try{data=JSON.parse(Buffer.concat(chunks).toString()||'{}');}catch{throw new InputError(400,'invalid JSON');}
  check(data&&typeof data==='object'&&!Array.isArray(data),400,'JSON object required');return data as Json;
}
function send(res:http.ServerResponse,status:number,body:unknown){res.writeHead(status,{'Content-Type':'application/json; charset=utf-8','Cache-Control':'no-store'});res.end(JSON.stringify(body));}
export async function handleBrowserSession(req:http.IncomingMessage,res:http.ServerResponse,parts:string[],tokenConfigured:boolean){
  try{
    // A tokenless dev runner accepts this privileged surface only from loopback.
    check(tokenConfigured||['127.0.0.1','::1','::ffff:127.0.0.1'].includes(req.socket.remoteAddress||''),401,'configure RUNNER_TOKEN for remote browser access');
    check(req.method==='POST',405,'POST required');const body=await read(req);
    if(parts.length===1){send(res,201,{ok:true,state:await open(body)});return;}
    if(parts.length===2&&parts[1]==='list'){
      const owner=ownerOf(body);send(res,200,{ok:true,sessions:[...sessions.values()].filter(s=>s.owner===owner&&!s.closed).map(s=>({
        session_id:s.id,url:s.latest.url,title:s.latest.title,revision:s.rev,allow_writes:s.allowWrites,last_active:new Date(s.touched).toISOString()
      }))});return;
    }
    check(parts.length===3,404,'unknown route');const s=requireSession(parts[1],ownerOf(body));
    if(parts[2]==='latest'){s.touched=Date.now();send(res,200,{ok:true,state:s.latest});return;}
    if(parts[2]==='action'){const result=await act(s,body);send(res,result.ok?200:422,result);return;}
    if(parts[2]==='close'){check(!s.busy,409,'session busy');await dispose(s);send(res,200,{ok:true});return;}
    throw new InputError(404,'unknown route');
  }catch(e){send(res,e instanceof InputError?e.status:502,{ok:false,error:e instanceof InputError?e.message:'browser session failed'});}
}
